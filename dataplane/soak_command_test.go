package main

import (
 "bytes"
 "encoding/json"
 "net/http/httptest"
 "os"
 "os/exec"
 "path/filepath"
 "strings"
 "testing"
)

func TestSyntheticSoakCommandSmoke(t *testing.T) {
 binary:=os.Getenv("HOOKSTRIDE_SOAK_BINARY")
 if binary=="" {t.Skip("requires isolated synthetic soak binary")}
 ctx,pool:=deliveryTestDatabase(t)
 first:=seedTenant(t,ctx,pool,100)
 second:=seedTenant(t,ctx,pool,100)
 store:=postgresStore{pool}
 server:=httptest.NewServer(api{writes:store,reads:store}.routes())
 defer server.Close()
 root:=t.TempDir()
 manifestPath:=filepath.Join(root,"manifest.json")
 journalPath:=filepath.Join(root,"journal.tsv")
 manifest:=map[string]any{
  "run":"ci-soak-smoke","duration_seconds":2,
  "projects":[]map[string]any{
   {"project":first.project,"destination":first.endpoints[0],"key":first.key,"count":10},
   {"project":second.project,"destination":second.endpoints[0],"key":second.key,"count":3},
  },
 }
 raw,err:=json.Marshal(manifest)
 if err!=nil {t.Fatal(err)}
 if err:=os.WriteFile(manifestPath,raw,0600);err!=nil {t.Fatal(err)}
 invoke:=func(args ...string)error {
  command:=exec.CommandContext(ctx,binary,args...)
  command.Env=append(os.Environ(),"HOOKSTRIDE_SYNTHETIC_SOAK=1","HOOKSTRIDE_SOAK_DATABASE_URL="+os.Getenv("HOOKSTRIDE_DATA_PLANE_TEST_DATABASE_URL"))
  // The manifest path, not credentials, is in the command arguments.
  // Do not print arbitrary subprocess output in test logs.
  return command.Run()
 }
 if err:=invoke("-manifest",manifestPath,"-origin",server.URL,"-journal",journalPath,"-workers","8","-queue","32");err!=nil {t.Fatalf("synthetic intake smoke failed: %v",err)}
 if err:=invoke("-verify","-manifest",manifestPath,"-journal",journalPath);err!=nil {t.Fatalf("durable journal verification failed: %v",err)}
 journal,err:=os.ReadFile(journalPath);if err!=nil{t.Fatal(err)}
 if bytes.Contains(journal,[]byte(first.key)) || bytes.Contains(journal,[]byte(second.key)){t.Fatal("journal leaked credential")}
 lines:=strings.Split(strings.TrimSuffix(string(journal),"\n"),"\n")
 if len(lines)!=14{t.Fatalf("journal has %d lines",len(lines))}
 fields:=strings.Split(lines[1],"\t")
 if len(fields)!=8{t.Fatal("invalid journal columns")}
 fields[5]="00000000-0000-0000-0000-000000000000"
 lines[1]=strings.Join(fields,"\t")
 tampered:=filepath.Join(root,"tampered.tsv")
 if err:=os.WriteFile(tampered,[]byte(strings.Join(lines,"\n")+"\n"),0600);err!=nil{t.Fatal(err)}
 if err:=invoke("-verify","-manifest",manifestPath,"-journal",tampered);err==nil{t.Fatal("incorrect acknowledged identity passed database verification")}
}
