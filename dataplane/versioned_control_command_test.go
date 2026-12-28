package main

import (
    "crypto/ed25519"
    "crypto/rand"
    "crypto/sha256"
    "encoding/base64"
    "encoding/hex"
    "encoding/json"
    "os"
    "strings"
    "testing"
    "time"
)

func TestVersionedControlCommandExactEnvelope(t *testing.T) {
    public, private, err := ed25519.GenerateKey(rand.Reader)
    if err != nil { t.Fatal(err) }
    publicDigest := sha256.Sum256(public)
    keyID := hex.EncodeToString(publicDigest[:])
    now := time.Unix(1800000000,0)
    id := "12345678-1234-1234-1234-123456789abc"
    done := `{"source":"destination_setup"}`
    digest := sha256.Sum256([]byte(done))
    command := versionedControlCommand{Contract:versionedControlContract, Action:"quick",
        Actor:id, Session:id, Membership:id, Role:"developer", Workspace:id, Project:id,
        Handoff:id, RequestID:id, Target:id, Manifest:strings.Repeat("a",64), Generation:7,
        MFAMode:"regular", IssuedAt:now.Unix(), ExpiresAt:now.Unix()+15,
        Destination:id,EventType:"webhook.test",PayloadJSON:done,PayloadSHA256:hex.EncodeToString(digest[:])}
    body, err := json.Marshal(command)
    if err != nil { t.Fatal(err) }
    proof := func(b []byte) string { return base64.RawURLEncoding.EncodeToString(ed25519.Sign(private, append([]byte(versionedControlDomain), b...))) }
    if _,err:=verifyVersionedControlCommand(body,keyID,proof(body),public,now);err!=nil {t.Fatal(err)}
    for name, altered:=range map[string][]byte{
        "duplicate":[]byte(strings.Replace(string(body),`"role":"developer"`,`"role":"developer","role":"developer"`,1)),
        "case":[]byte(strings.Replace(string(body),`"role":`,`"ROLE":`,1)),
        "foreign role":[]byte(strings.Replace(string(body),`"developer"`,`"viewer"`,1)),
        "raw digest":[]byte(strings.Replace(string(body), command.PayloadSHA256, strings.Repeat("0",64),1)),
        "wrong action":[]byte(strings.Replace(string(body),`"quick"`,`"replay"`,1)),
        "zero generation":[]byte(strings.Replace(string(body),`"generation":7`,`"generation":0`,1)),
        "bad manifest":[]byte(strings.Replace(string(body), command.Manifest, strings.Repeat("z",64),1)),
    } {
        t.Run(name,func(t *testing.T){ if _,err:=verifyVersionedControlCommand(altered,keyID,proof(altered),public,now);err==nil {t.Fatal("accepted invalid signed command")} })
    }
    if _,err:=verifyVersionedControlCommand(body,keyID,proof(body),public,now.Add(15*time.Second));err==nil {t.Fatal("accepted expired proof")}
    command.Action="bulk_replay"
    command.Destination=""
    command.EventType=""
    command.PayloadJSON=""
    command.PayloadSHA256=""
    command.SourceEvents=[]string{id,"12345678-1234-1234-1234-123456789abd"}
    body,err=json.Marshal(command)
    if err!=nil {t.Fatal(err)}
    if _,err:=verifyVersionedControlCommand(body,keyID,proof(body),public,now);err!=nil {t.Fatal(err)}
    duplicate:=[]byte(strings.Replace(string(body),command.SourceEvents[1],id,1))
    if _,err:=verifyVersionedControlCommand(duplicate,keyID,proof(duplicate),public,now);err==nil {t.Fatal("accepted duplicate source")}
    command.Action="studio_capability"
    command.SourceEvents=nil
    command.Destination=id
    body,err=json.Marshal(command)
    if err!=nil {t.Fatal(err)}
    if _,err:=verifyVersionedControlCommand(body,keyID,proof(body),public,now);err!=nil {t.Fatal(err)}
    command.Action="replay_capability"
    command.Destination=""
    body,err=json.Marshal(command)
    if err!=nil {t.Fatal(err)}
    if _,err:=verifyVersionedControlCommand(body,keyID,proof(body),public,now);err!=nil {t.Fatal(err)}
}


func TestVersionedControlCommandPythonEnvelope(t *testing.T) {
    encoded:=os.Getenv("HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_BODY")
    if encoded=="" { t.Skip("requires exact disposable signed source envelope") }
    if os.Getenv("RUNNER_ENVIRONMENT")!="github-hosted" { t.Fatal("requires disposable hosted fixture") }
    body,err:=base64.StdEncoding.Strict().DecodeString(encoded)
    if err!=nil { t.Fatal("invalid synthetic body") }
    public,err:=base64.StdEncoding.Strict().DecodeString(os.Getenv("HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_PUBLIC"))
    if err!=nil || len(public)!=ed25519.PublicKeySize { t.Fatal("invalid synthetic public key") }
    command,err:=verifyVersionedControlCommand(body,
        os.Getenv("HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_KEYID"),
        os.Getenv("HOOKSTRIDE_PRIVATE_CONTROL_SYNTHETIC_SIGNATURE"),
        ed25519.PublicKey(public),time.Now())
    if err!=nil || command.Action!="quick" || command.EventType!="webhook.test" ||
        command.PayloadJSON!=`{"source":"destination_setup"}` ||
        command.Manifest!=strings.Repeat("b",64) || command.Generation<1 {
        t.Fatal("exact signed source envelope rejected")
    }
}
