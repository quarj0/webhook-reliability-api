package main

import (
	"errors"
	"net/http"
	"runtime/debug"
	"time"
)

func checkHealth() error {
	client := &http.Client{Timeout: 2 * time.Second}
	response, err := client.Get("http://127.0.0.1:8088/health/")
	if err != nil {
		return err
	}
	defer response.Body.Close()
	if response.StatusCode != http.StatusOK || response.Header.Get("X-Hookstride-Data-Plane") != "go" {
		return errors.New("Go API is unavailable")
	}
	return nil
}

func runtimeHealth() map[string]string {
	health := map[string]string{"status": "ok", "runtime": "go"}
	if info, ok := debug.ReadBuildInfo(); ok {
		var revision string
		var modified bool
		for _, setting := range info.Settings {
			switch setting.Key {
			case "vcs.revision":
				revision = setting.Value
			case "vcs.modified":
				modified = setting.Value == "true"
			}
		}
		if revision != "" && !modified {
			health["revision"] = revision
		}
	}
	return health
}
