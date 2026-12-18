package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/base64"
	"encoding/hex"
	"hash"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
)

var stampPattern = regexp.MustCompile("^[0-9]{1,12}$")
var paystackID = regexp.MustCompile("^whk_[A-Za-z0-9_-]+$")

func inboundSignature(provider, secret string, headers http.Header, body []byte, now time.Time) bool {
	header := func(key string) string {
		values := headers.Values(key)
		if len(values) != 1 {
			return ""
		}
		return values[0]
	}
	valid := func(algorithm func() hash.Hash, stamp, signature string) bool {
		supplied, err := hex.DecodeString(signature)
		if err != nil || len(supplied) != algorithm().Size() {
			return false
		}
		mac := hmac.New(algorithm, []byte(secret))
		if stamp != "" {
			ts, err := strconv.ParseInt(stamp, 10, 64)
			if err != nil || !stampPattern.MatchString(stamp) || ts < now.Unix()-300 || ts > now.Unix()+300 {
				return false
			}
			mac.Write([]byte(stamp + "."))
		}
		mac.Write(body)
		return hmac.Equal(supplied, mac.Sum(nil))
	}
	switch provider {
	case "shopify":
		supplied, err := base64.StdEncoding.Strict().DecodeString(header("X-Shopify-Hmac-Sha256"))
		if err != nil || len(supplied) != sha256.Size {
			return false
		}
		mac := hmac.New(sha256.New, []byte(secret))
		mac.Write(body)
		return hmac.Equal(supplied, mac.Sum(nil))
	case "github", "custom":
		key := "X-Hub-Signature-256"
		stamp := ""
		if provider == "custom" {
			key = "X-Webhook-Signature"
			stamp = header("X-Webhook-Timestamp")
			if stamp == "" {
				return false
			}
		}
		supplied, ok := strings.CutPrefix(header(key), "sha256=")
		return ok && valid(sha256.New, stamp, supplied)
	case "stripe", "paystack":
		key := "Stripe-Signature"
		algorithm := sha256.New
		if provider == "paystack" {
			algorithm = sha512.New
			if !strings.HasPrefix(secret, "whsec_") {
				return valid(algorithm, "", header("X-Paystack-Signature"))
			}
			key = "Paystack-Signature"
		}
		var stamps, signatures []string
		for _, part := range strings.Split(header(key), ",") {
			k, v, _ := strings.Cut(strings.TrimSpace(part), "=")
			switch k {
			case "t":
				stamps = append(stamps, v)
			case "v1":
				signatures = append(signatures, v)
			}
		}
		if len(stamps) != 1 || !stampPattern.MatchString(stamps[0]) {
			return false
		}
		for _, s := range signatures {
			if provider == "paystack" {
				id, v, ok := strings.Cut(s, ":")
				if !ok || !paystackID.MatchString(id) {
					continue
				}
				s = v
			}
			if valid(algorithm, stamps[0], s) {
				return true
			}
		}
	}
	return false
}
