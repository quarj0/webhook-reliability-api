package main

import (
	"errors"
	"net/http"
	"runtime/debug"
	"time"
)

func checkHealth() error {
	return checkLocalReady("http://127.0.0.1:8088")
}

func checkLocalReady(origin string) error {
	client := &http.Client{
		Transport: &http.Transport{Proxy: nil},
		Timeout: 2 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error {
			return http.ErrUseLastResponse
		},
	}
	defer client.CloseIdleConnections()
	return checkAPIReadiness(client, origin)
}

func checkAPIReadiness(client *http.Client, origin string) error {
	response, err := client.Get(origin + "/ready/")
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


