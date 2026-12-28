package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"io"
	"os"
	"regexp"
	"strings"
)

type inboundRoute struct {
	Pattern         string                  `json:"event_pattern"`
	Reference       string                  `json:"reference,omitempty"`
	Destination     string                  `json:"destination"`
	Conditions      []routeCondition        `json:"conditions,omitempty"`
	TypedConditions *typedRouteConditionSet `json:"-"`
}
type inboundSource struct {
	ID               string                    `json:"id"`
	Project          string                    `json:"project"`
	Provider         string                    `json:"provider"`
	Secret           string                    `json:"secret"`
	Routes           []inboundRoute            `json:"routes"`
	ReferenceRouting bool                      `json:"reference_routing,omitempty"`
	ReferencePath    string                    `json:"reference_path,omitempty"`
	Transforms       map[string][]payloadField `json:"transforms,omitempty"`
	snapshot         []byte
	activation       string // database ownership fence; never accepted from a request
	commitProof      []byte
	billingRouteMode string // trusted classifier result; never decoded from a request
}

var routePattern = regexp.MustCompile(`^([a-zA-Z0-9._:-]+\*?|\*)$`)

func inboundConfig(path, pilotProject string) (map[string]inboundSource, error) {
	if path == "" {
		return nil, nil
	}
	f, err := os.Open(path)
	if err != nil {
		return nil, errors.New("cannot open inbound source configuration")
	}
	defer f.Close()
	data, err := io.ReadAll(io.LimitReader(f, 1<<20+1))
	if err != nil || len(data) > 1<<20 {
		return nil, errors.New("invalid inbound configuration size")
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.DisallowUnknownFields()
	var sources []inboundSource
	invalid := errors.New("invalid inbound source configuration")
	if decodeOne(d, &sources) != nil || len(sources) == 0 {
		return nil, invalid
	}
	registry := make(map[string]inboundSource)
	secrets := map[[32]byte]bool{}
	for _, s := range sources {
		if !uuidPattern.MatchString(s.ID) || !uuidPattern.MatchString(s.Project) || s.Project != pilotProject || len(s.Secret) < 16 || s.ReferenceRouting || s.ReferencePath != "" {
			return nil, invalid
		}
		digest := sha256.Sum256([]byte(s.Secret))
		if secrets[digest] {
			return nil, invalid
		}
		secrets[digest] = true
		s.ID = strings.ToLower(s.ID)
		if _, exists := registry[s.ID]; exists {
			return nil, invalid
		}
		switch s.Provider {
		case "custom", "github", "paystack", "stripe", "shopify":
		default:
			return nil, invalid
		}
		for _, route := range s.Routes {
			if !routePattern.MatchString(route.Pattern) || !uuidPattern.MatchString(route.Destination) || !route.validConditions() {
				return nil, invalid
			}
		}
		if !validInboundTransforms(s) {
			return nil, invalid
		}
		registry[s.ID] = s
	}
	return registry, nil
}
