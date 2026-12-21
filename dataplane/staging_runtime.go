package main

import "os"

// Only explicit staging commands opt out of legacy project selectors. Generic
// commands keep their existing conflict checks, including on production.
func stagingRuntimeCommand(command string) (string, error) {
	switch command {
	case "staging-serve":
		command = "serve"
	case "staging-serve-public-ingress":
		command = "serve-public-ingress"
	case "staging-deliver-project":
		command = "deliver-project"
	default:
		return command, nil
	}
	for _, name := range []string{
		"HOOKSTRIDE_GO_DELIVERY_PROJECT_ID",
		"HOOKSTRIDE_GO_DELIVERY_WORKER_PROJECT_IDS",
		"HOOKSTRIDE_GO_DASHBOARD_PROJECT_ID",
		"HOOKSTRIDE_GO_INBOUND_CONFIG_FILE",
	} {
		if err := os.Unsetenv(name); err != nil {
			return "", err
		}
	}
	return command, nil
}
