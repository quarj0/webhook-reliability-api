package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"strings"
	"time"
	"unicode/utf8"
)

const versionedControlDomain = "hookstride:versioned-control-command:v1\x00"
const versionedControlContract = "hookstride.versioned-control.v1"

type versionedControlCommand struct {
	Contract string `json:"contract"`
	Action string `json:"action"`
	Actor string `json:"actor"`
	Session string `json:"session"`
	Membership string `json:"membership"`
	Role string `json:"role"`
	Project string `json:"project"`
	Workspace string `json:"workspace"`
	Handoff string `json:"handoff"`
	RequestID string `json:"request_id"`
	Target string `json:"target"`
	Manifest string `json:"manifest"`
	Generation int64 `json:"generation"`
	MFAMode string `json:"mfa_mode"`
	IssuedAt int64 `json:"issued_at"`
	ExpiresAt int64 `json:"expires_at"`
	Destination string `json:"destination,omitempty"`
	EventType string `json:"event_type,omitempty"`
	PayloadJSON string `json:"payload_json,omitempty"`
	PayloadSHA256 string `json:"payload_sha256,omitempty"`
	SourceEvent string `json:"source_event,omitempty"`
	SourceEvents []string `json:"source_events,omitempty"`
}

func exactVersionedControlID(id string) bool {
	return uuidPattern.MatchString(id) && id == strings.ToLower(id) && id != "00000000-0000-0000-0000-000000000000"
}

// Strictly reject duplicate keys even from a signed body. The signing side
// emits sorted JSON, but Go need not reproduce Python's Unicode escaping.
func uniqueControlFields(body []byte) (map[string]bool, error) {
	decoder := json.NewDecoder(bytes.NewReader(body))
	start, err := decoder.Token()
	if err != nil || start != json.Delim('{') { return nil, errAuthorization }
	fields := map[string]bool{}
	for decoder.More() {
		value, err := decoder.Token()
		key, ok := value.(string)
		if err != nil || !ok || fields[key] { return nil, errAuthorization }
		fields[key] = true
		var raw json.RawMessage
		if err := decoder.Decode(&raw); err != nil { return nil, errAuthorization }
	}
	end, err := decoder.Token()
	if err != nil || end != json.Delim('}') { return nil, errAuthorization }
	if _, err := decoder.Token(); !errors.Is(err, io.EOF) { return nil, errAuthorization }
	return fields,nil
}

func verifyVersionedControlCommand(body []byte, keyID, proof string, public ed25519.PublicKey, now time.Time) (versionedControlCommand,error) {
	var command versionedControlCommand
	if len(body)==0 || len(body)>6*maxPayload+4096 || !utf8.Valid(body) || len(public)!=ed25519.PublicKeySize || len(keyID)!=64 || len(proof)!=86 {
		return command,errAuthorization
	}
	keyDigest:=sha256.Sum256(public)
	signature,err:=base64.RawURLEncoding.Strict().DecodeString(proof)
	if err!=nil || len(signature)!=ed25519.SignatureSize || base64.RawURLEncoding.EncodeToString(signature)!=proof ||
		hex.EncodeToString(keyDigest[:])!=keyID || !ed25519.Verify(public,append([]byte(versionedControlDomain),body...),signature) {
		return command,errAuthorization
	}
	fields,err:=uniqueControlFields(body)
	if err!=nil { return command,err }
	for _, field := range []string{"contract","action","actor","session","membership","role","project","workspace","handoff","request_id","target","manifest","generation","issued_at","expires_at","mfa_mode"} {
		if !fields[field] { return command, errAuthorization }
	}
	decoder:=json.NewDecoder(bytes.NewReader(body)); decoder.DisallowUnknownFields()
	if err:=decodeOne(decoder,&command); err!=nil || command.Contract!=versionedControlContract ||
		command.IssuedAt<now.Unix()-15 || command.IssuedAt>now.Unix()+2 || command.ExpiresAt<=now.Unix() ||
		command.ExpiresAt<=command.IssuedAt || command.ExpiresAt>command.IssuedAt+15 {
		return command,errAuthorization
	}
	for _,id:=range []string{command.Actor,command.Session,command.Membership,command.Workspace,command.Project,command.Handoff,command.RequestID,command.Target} {
		if !exactVersionedControlID(id) { return command,errAuthorization }
	}
	if !validBillingManifest(command.Manifest) || command.Generation<1 { return command,errAuthorization }
	if command.Role!="owner" && command.Role!="admin" && command.Role!="developer" { return command,errAuthorization }
	if command.MFAMode!="regular" && command.MFAMode!="deferred" { return command,errAuthorization }
	switch command.Action {
	case "studio","quick":
		if len(fields)!=20 || !fields["destination"] || !fields["event_type"] || !fields["payload_json"] || !fields["payload_sha256"] || fields["source_event"] || fields["source_events"] || !exactVersionedControlID(command.Destination) ||
			len(command.EventType)<1 || len(command.EventType)>160 || strings.TrimSpace(command.EventType)=="" ||
			len(command.PayloadJSON)<1 || len(command.PayloadJSON)>maxPayload || !json.Valid([]byte(command.PayloadJSON)) {
			return command,errAuthorization
		}
		for _,c:=range command.EventType { if c<32 || c>126 { return command,errAuthorization } }
		rawDigest:=sha256.Sum256([]byte(command.PayloadJSON))
		if hex.EncodeToString(rawDigest[:])!=command.PayloadSHA256 ||
			(command.Action=="quick" && (command.EventType!="webhook.test" || command.PayloadJSON!=`{"source":"destination_setup"}`)) {
			return command,errAuthorization
		}
	case "replay","bulk_replay":
		if len(fields)!=17 ||
			fields["destination"] || fields["event_type"] || fields["payload_json"] || fields["payload_sha256"] {
			return command,errAuthorization
		}
		if command.Action=="replay" {
			if !fields["source_event"] || fields["source_events"] || !exactVersionedControlID(command.SourceEvent) { return command,errAuthorization }
		} else {
			if !fields["source_events"] || fields["source_event"] || len(command.SourceEvents)<1 || len(command.SourceEvents)>25 { return command,errAuthorization }
			seen:=map[string]bool{}
			for _,source:=range command.SourceEvents {
				if seen[source] || !exactVersionedControlID(source) { return command,errAuthorization }
				seen[source]=true
			}
		}
	case "studio_capability":
		if len(fields)!=17 || !fields["destination"] || !exactVersionedControlID(command.Destination) {
			return command,errAuthorization
		}
	case "replay_capability":
		if len(fields)!=16 { return command,errAuthorization }
	default:
		return command,errAuthorization
	}
	return command,nil
}
