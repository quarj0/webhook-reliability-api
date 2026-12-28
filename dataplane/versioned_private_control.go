package main

import (
    "context"
    "crypto/ed25519"
    "crypto/sha256"
    "encoding/json"
    "errors"
    "io"
    "net/http"
    "time"

    "github.com/jackc/pgx/v5/pgconn"
    "github.com/jackc/pgx/v5/pgxpool"
)

const privateVersionedControlPath = "/internal/v2/dashboard-control/"
const privateVersionedControlMarker = "X-Hookstride-Versioned-Control-V1"

type privateControlStore struct {
    reader, writer *pgxpool.Pool
    target, manifest string
}

func (s privateControlStore) verifier(ctx context.Context) (ed25519.PublicKey,error) {
    var public []byte
    var target,manifest string
    err:=s.reader.QueryRow(ctx,`
        SELECT public_key,target_id::text,runtime_manifest_digest
        FROM hookstride_data.versioned_private_control_read_verifier()`).Scan(&public,&target,&manifest)
    if err!=nil || len(public)!=ed25519.PublicKeySize || target!=s.target || manifest!=s.manifest {
        return nil,errors.New("private command verifier unavailable")
    }
    return ed25519.PublicKey(public),nil
}

func privateControlStoreError(err error) error {
    var pgErr *pgconn.PgError
    if errors.As(err,&pgErr) {
        switch pgErr.Code {
        case "HS401":return errAuthorization
        case "HS400":return errDestination
        case "HS409":return errConflict
        case "HS404":return errNotFound
        case "HSR09":return errNotReplayable
        case "HS429":return errQuota
        case "HS430":return errCreditHoldFull
        }
    }
    return errors.New("private command could not be confirmed")
}

func (s privateControlStore) capability(ctx context.Context,body []byte,keyID string) (json.RawMessage,error) {
    var result []byte
    if err:=s.reader.QueryRow(ctx,`
        SELECT hookstride_data.versioned_private_control_capability($1::jsonb,$2)`,
        body,keyID).Scan(&result);err!=nil {
        return nil,privateControlStoreError(err)
    }
    if len(result)==0 || len(result)>8192 || !json.Valid(result) { return nil,errors.New("private capability unavailable") }
    return json.RawMessage(result),nil
}

func (s privateControlStore) accept(ctx context.Context,body []byte,keyID string,command versionedControlCommand,source string) (event,bool,error) {
    var canonical,raw,replay any
    if source!="" {
        replay=source
    } else {
        items,err:=normalizeDeliveries([]delivery{{Endpoint:command.Destination,Type:command.EventType,Payload:json.RawMessage(command.PayloadJSON)}})
        if err!=nil || len(items)!=1 { return event{},false,errDestination }
        normalized,err:=json.Marshal(items)
        if err!=nil { return event{},false,err }
        originals,err:=json.Marshal(map[string]string{command.Destination:command.PayloadJSON})
        if err!=nil { return event{},false,err }
        canonical,raw=string(normalized),originals
    }
    digest:=sha256.Sum256(body)
    var nonce []byte
    if err:=s.reader.QueryRow(ctx,`
        SELECT hookstride_data.versioned_private_control_observe($1::jsonb,$2::bytea,$3,$4::uuid)`,
        body,digest[:],keyID,replay).Scan(&nonce);err!=nil || len(nonce)!=32 {
        if err==nil { err=errors.New("private proof unavailable") }
        return event{},false,privateControlStoreError(err)
    }
    // One exact write statement. No retry or alternate credential/path after
    // an uncertain result. A later explicit same-request-ID replay can safely
    // reconcile the stored canonical receipt.
    var result,replayBody []byte
    var duplicate bool
    var accepted time.Time
    if err:=s.writer.QueryRow(ctx,`
        SELECT result,duplicate,accepted_at,replay_payload FROM hookstride_data.versioned_private_control_accept(
            $1::bytea,$2::text,$3::jsonb,$4::uuid)`,nonce,canonical,raw,replay).Scan(
            &result,&duplicate,&accepted,&replayBody);err!=nil {
        return event{},false,privateControlStoreError(err)
    }
    var receipts []event
    if len(replayBody)!=0 || json.Unmarshal(result,&receipts)!=nil || len(receipts)!=1 ||
        !exactVersionedControlID(receipts[0].ID) || !exactVersionedControlID(receipts[0].Endpoint) {
        return event{},false,errors.New("private receipt unavailable")
    }
    receipt:=receipts[0]
    if source!="" {
        if receipt.ReplayedFrom==nil || *receipt.ReplayedFrom!=source || receipt.ID==source ||
            receipt.Status==heldCreditStatus || receipt.Status=="expired_for_credits" {
            return event{},false,errors.New("private replay receipt unavailable")
        }
    } else if receipt.Endpoint!=command.Destination || receipt.Type!=command.EventType {
        return event{},false,errors.New("private Studio receipt unavailable")
    }
    if !duplicate && (accepted.IsZero() || (receipt.Status!="pending" &&
        (source!="" || receipt.Status!=heldCreditStatus || receipt.CreditHoldExpiresAt==nil ||
          receipt.CreditHoldExpiresAt.Sub(accepted)!=24*time.Hour))) {
        return event{},false,errors.New("private fresh receipt unavailable")
    }
    if duplicate && receipt.Status==heldCreditStatus && receipt.CreditHoldExpiresAt!=nil &&
        !receipt.CreditHoldExpiresAt.After(accepted) {
        receipt.Status="expired_for_credits"
    }
    return receipt,duplicate,nil
}

func privateControlReplayItem(source string,receipt event,duplicate bool,err error) bulkReplayItem {
    item:=bulkReplayItem{SourceID:source}
    switch {
    case err==nil:
        item.EventID=receipt.ID;item.Status=http.StatusCreated
        if duplicate { item.Status=http.StatusOK }
    case errors.Is(err,errAuthorization):
        item.Status,item.Code=http.StatusUnauthorized,"UNAUTHORIZED"
    case errors.Is(err,errNotFound):
        item.Status,item.Code=http.StatusNotFound,"EVENT_NOT_FOUND"
    case errors.Is(err,errNotReplayable):
        item.Status,item.Code=http.StatusConflict,"EVENT_NOT_REPLAYABLE"
    case errors.Is(err,errQuota):
        item.Status,item.Code=http.StatusTooManyRequests,"EVENT_QUOTA_EXCEEDED"
    case errors.Is(err,errConflict):
        item.Status,item.Code=http.StatusConflict,"IDEMPOTENCY_KEY_CONFLICT"
    case errors.Is(err,errDestination):
        item.Status,item.Code=http.StatusBadRequest,"DESTINATION_UNAVAILABLE"
    default:
        item.Status,item.Code,item.RetryAfterSeconds=http.StatusServiceUnavailable,"REPLAY_UNCONFIRMED",1
    }
    return item
}

// Only mounted on the existing private service listener, not public routes.
// This retains shared global project rate, fairness and concurrency gates.
func (a api) versionedPrivateControlRoutes(s privateControlStore) http.Handler {
    mux:=http.NewServeMux()
    mux.HandleFunc("POST "+privateControlWirePath+"{$}",bounded(make(chan struct{},1),s.wireHandler))
    mux.HandleFunc("POST "+privateVersionedControlPath+"{$}", bounded(make(chan struct{},4),func(w http.ResponseWriter,r *http.Request){
        w.Header().Set("Cache-Control","private, no-store")
        w.Header().Set("X-Hookstride-Data-Plane","go")
        w.Header().Set(privateVersionedControlMarker,"1")
        keys,signatures:=r.Header.Values("X-Hookstride-Control-Key"),r.Header.Values("X-Hookstride-Control-Proof")
        if len(keys)!=1 || len(keys[0])!=64 || len(signatures)!=1 || len(signatures[0])!=86 ||
            r.Host!="hookstride-go-dashboard:8092" || r.Header.Get("Content-Type")!="application/json" ||
            r.Header.Get("Content-Encoding")!="" || r.Header.Get("Authorization")!="" ||
            r.URL.RawQuery!="" || r.URL.ForceQuery {
            writeStoreError(w,errAuthorization);return
        }
        body,err:=io.ReadAll(http.MaxBytesReader(w,r.Body,6*maxPayload+4096))
        if err!=nil {
            writeError(w,http.StatusBadRequest,"invalid private command");return
        }
        lookup,cancel:=context.WithTimeout(r.Context(),2*time.Second)
        public,err:=s.verifier(lookup);cancel()
        if err!=nil {writeStoreError(w,err);return}
        command,err:=verifyVersionedControlCommand(body,keys[0],signatures[0],public,time.Now())
        if err!=nil || command.Target!=s.target || command.Manifest!=s.manifest {
            writeStoreError(w,errAuthorization);return
        }
        ctx,cancel:=context.WithDeadline(r.Context(),time.Unix(command.ExpiresAt,0));defer cancel()
        r=r.WithContext(ctx)
        digest:=sha256.Sum256([]byte(versionedControlContract+":"+command.Project))
        releaseAuth,stage:=a.admission.acquireAuthContext(ctx,digest)
        if releaseAuth==nil {a.admission.reject(w,http.StatusServiceUnavailable,stage);return}
        capability:=command.Action=="studio_capability" || command.Action=="replay_capability"
        // Authenticate the current session/project before consuming any
        // project admission rate slot. The proof and debit each recheck.
        value,err:=s.capability(ctx,body,keys[0]);releaseAuth()
        if err!=nil {writeStoreError(w,err);return}
        if capability {writeJSON(w,http.StatusOK,value);return}
        release:=a.admission.enter(w,r,command.Project)
        if release==nil {return}
        defer release()
        descriptor:=map[string]any{"contract":versionedControlContract,"project":command.Project,
            "workspace":command.Workspace,"handoff":command.Handoff,"generation":command.Generation,
            "target":command.Target,"manifest":command.Manifest,"request_id":command.RequestID}
        if command.Action=="studio" || command.Action=="quick" {
            receipt,duplicate,err:=s.accept(ctx,body,keys[0],command,"")
            if err!=nil {writeStoreError(w,err);return}
            status:=http.StatusCreated
            if duplicate {status=http.StatusOK} else if receipt.Status==heldCreditStatus {status=http.StatusAccepted}
            descriptor["destination"]=command.Destination
            descriptor["id"]=receipt.ID;descriptor["event_type"]=receipt.Type
            descriptor["status"]=receipt.Status;descriptor["credit_hold_expires_at"]=receipt.CreditHoldExpiresAt
            writeJSON(w,status,descriptor);return
        }
        sources:=command.SourceEvents
        if command.Action=="replay" {sources=[]string{command.SourceEvent}}
        results:=make([]bulkReplayItem,0,len(sources))
        for _,source:=range sources {
            receipt,duplicate,err:=s.accept(ctx,body,keys[0],command,source)
            item:=privateControlReplayItem(source,receipt,duplicate,err)
            if command.Action=="replay" {descriptor["result"]=item;writeJSON(w,item.Status,descriptor);return}
            results=append(results,item)
        }
        descriptor["results"]=results
        writeJSON(w,http.StatusOK,descriptor)
    }))
    return mux
}

func privateControlMux(a api, legacy http.Handler, store *privateControlStore) http.Handler {
    mux:=http.NewServeMux()
    mux.Handle("/",legacy)
    if store!=nil {
        mux.Handle(privateVersionedControlPath,a.versionedPrivateControlRoutes(*store))
    } else {
        mux.HandleFunc(privateVersionedControlPath,func(w http.ResponseWriter,r *http.Request){
            w.Header().Set("Cache-Control","private, no-store")
            writeError(w,http.StatusServiceUnavailable,"private control temporarily unavailable")
        })
    }
    return mux
}
