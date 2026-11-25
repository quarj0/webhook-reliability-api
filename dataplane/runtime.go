package main

import "runtime/debug"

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
