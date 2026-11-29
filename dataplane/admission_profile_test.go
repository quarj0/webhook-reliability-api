package main

import (
	"testing"
	"time"
)

func TestProjectAdmissionProfile(t *testing.T) {
	settings:=map[string]string{}
	env:=func(key string)string{return settings[key]}
	a,err:=configuredProjectAdmission(postgresStore{},postgresStore{},env)
	if err!=nil || a!=nil {t.Fatalf("default should remain disabled: %v",err)}
	settings["HOOKSTRIDE_GO_ADMISSION_PROFILE"]="capacity-candidate"
	if a,err= configuredProjectAdmission(postgresStore{},postgresStore{},env);err==nil || a!=nil {t.Fatal("missing flags allowed")}
	for _,key:=range []string{"HOOKSTRIDE_GO_SHARED_ADMISSION","HOOKSTRIDE_GO_TOKEN_BUCKET","HOOKSTRIDE_GO_GROUPED_RATE"} {settings[key]="1"}
	a,err=configuredProjectAdmission(postgresStore{},postgresStore{},env)
	if err!=nil || a==nil || a.perProject!=64 || a.capacity!=224 || a.fair.capacity!=64 || a.fair.maxWaiting!=160 || cap(a.auth)!=64 || a.authPerKey!=16 || a.authQueue==nil || a.authQueue.capacity!=64 || a.authQueue.perProject!=16 || a.authQueue.maxWaiting!=64 || a.authQueue.maxWaitingPerProject!=16 || a.authWait!=250*time.Millisecond || a.writerWait!=2*time.Second || a.rate==nil || !a.rateBeforeWriter || a.rateWait!=250*time.Millisecond {t.Fatalf("candidate configuration mismatch: %v",err)}
	settings["HOOKSTRIDE_GO_ADMISSION_PROFILE"]="default"
	a,err=configuredProjectAdmission(postgresStore{},postgresStore{},env)
	if err!=nil || a==nil || a.perProject!=4 || a.capacity!=32 || a.fair.capacity!=12 || a.writerWait!=100*time.Millisecond || a.localQueue==nil || a.authQueue!=nil || a.rateBeforeWriter {t.Fatalf("default changed: %v",err)}
	settings["HOOKSTRIDE_GO_ADMISSION_PROFILE"]="invalid"
	if a,err=configuredProjectAdmission(postgresStore{},postgresStore{},env);err==nil || a!=nil {t.Fatal("unknown profile accepted")}
}
