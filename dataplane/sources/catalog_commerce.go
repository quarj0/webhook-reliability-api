package sources

// CommerceProviders returns 3 verified native e-commerce webhook sources.
func CommerceProviders() []ProviderSpec {
	return []ProviderSpec{
		{
			Slug:                "bigcommerce",
			DisplayName:         "BigCommerce",
			Category: CategoryCommerce,
			DocsURL:             "https://docs.bigcommerce.com/developer/docs/integrations/webhooks/overview",
			Scheme:              SchemeStandardWebhooks,
			Hash:                HashSHA256,
			Encoding:            EncodingBase64,
			SignatureHeader:     "Webhook-Signature",
			TimestampHeader:     "Webhook-Timestamp",
			IDHeader:            "Webhook-Id",
			TimestampTolerance:  300,
			RequireTimestamp:    true,
			SecretPrefixToStrip: "whsec_",
			Base64DecodeSecret:  true,
			EventTypeJSONPath:   "scope",
			Verified:            true,
		},
		{
			Slug:              "shopify",
			DisplayName:       "Shopify",
			Category: CategoryCommerce,
			DocsURL:           "https://shopify.dev/docs/apps/build/webhooks/verify",
			Scheme:            SchemeHMACBody,
			Hash:              HashSHA256,
			Encoding:          EncodingBase64,
			SignatureHeader:   "X-Shopify-Hmac-Sha256",
			EventTypeHeader:   "X-Shopify-Topic",
			DeliveryIDHeader:  "X-Shopify-Webhook-Id",
			Verified:          true,
		},
		{
			Slug:              "woocommerce",
			DisplayName:       "WooCommerce",
			Category: CategoryCommerce,
			DocsURL:           "https://developer.woocommerce.com/docs/apis/rest-api/v2/webhooks/",
			Scheme:            SchemeHMACBody,
			Hash:              HashSHA256,
			Encoding:          EncodingBase64,
			SignatureHeader:   "X-WC-Webhook-Signature",
			EventTypeHeader:   "X-WC-Webhook-Topic",
			DeliveryIDHeader:  "X-WC-Webhook-Delivery-ID",
			Verified:          true,
		},
	}
}
