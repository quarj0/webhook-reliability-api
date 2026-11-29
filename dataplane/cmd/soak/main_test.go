package main

import(
 "bytes"
 "context"
 "encoding/csv"
 "fmt"
 "net/http"
 "net/http/httptest"
 "strings"
 "testing"
 "time"
)
func fixture() manifest {return manifest{Run:"fixture-123",DurationSeconds:1,Projects:[]tenant{
 {Project:"00000000-0000-0000-0000-000000000001",Destination:"00000000-0000-0000-0000-000000000011",Key:"synthetic-key-one",Count:3},
 {Project:"00000000-0000-0000-0000-000000000002",Destination:"00000000-0000-0000-0000-000000000012",Key:"synthetic-key-two",Count:2},
 }}}
func TestOriginAndManifest(t *testing.T){
 for _,s:=range []string{"https://127.0.0.1:8","http://localhost:8","http://192.168.1.1:8","http://127.0.0.1","http://127.0.0.1:8/a","http://127.0.0.1:8?q=x"}{
  if _,err:=origin(s);err==nil{t.Fatal("accepted invalid origin",s)}
 }
 if _,err:=origin("http://[::1]:8080");err!=nil{t.Fatal(err)}
 m:=fixture();if err:=validate(m);err!=nil{t.Fatal(err)}
 m.Projects[1].Project=m.Projects[0].Project
 if validate(m)==nil{t.Fatal("duplicate project")}
}
func TestScheduleSpreadsQuietOffers(t *testing.T){
 d:=3*time.Hour
 if first,last:=dueOffset(d,0,10,149),dueOffset(d,9,10,149);first<0 || last<2*time.Hour || last>=d{t.Fatalf("bad quiet schedule %s %s",first,last)}
}
func TestStrictSoakJournal(t *testing.T){
 for _,reject:=range []bool{false,true}{
  t.Run(fmt.Sprint(reject),func(t *testing.T){
   m:=fixture()
   s:=httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter,r *http.Request){
    if !strings.HasPrefix(r.Header.Get("Idempotency-Key"),"soak-fixture-123-") || r.URL.Path!="/api/v1/events/" {t.Error("bad request")}
    if reject && r.Header.Get("Authorization")=="Bearer synthetic-key-two" {w.Header().Set("Retry-After","1");w.WriteHeader(429);fmt.Fprint(w,`{"code":"PROJECT_RATE_LIMIT"}`);return}
    w.WriteHeader(201);fmt.Fprint(w,`{"id":"00000000-0000-0000-0000-000000000099"}`)
   }));defer s.Close()
   var out bytes.Buffer
   err:=run(context.Background(),m,s.URL,4,8,&out)
   if (err!=nil)!=reject {t.Fatalf("unexpected run outcome %v",err)}
   reader:=csv.NewReader(bytes.NewReader(out.Bytes()));reader.Comma='\t'
   rows,err:=reader.ReadAll();if err!=nil || len(rows)!=6{t.Fatalf("journal rows=%d err=%v",len(rows),err)}
   if strings.Contains(out.String(),"synthetic-key"){t.Fatal("credential leaked")}
  })
 }
}
