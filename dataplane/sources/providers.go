package sources

// Providers returns all 90 verified native incoming webhook sources,
// organized by category. Competitor webhook platforms are excluded.
func Providers() []ProviderSpec {
	groups := [][]ProviderSpec{
		PaymentsProviders(),
		CommerceProviders(),
		DeveloperProviders(),
		MessagingProviders(),
		IdentityProviders(),
		ProductivityProviders(),
		PlatformProviders(),
	}
	total := 0
	for _, g := range groups {
		total += len(g)
	}
	all := make([]ProviderSpec, 0, total)
	for _, g := range groups {
		all = append(all, g...)
	}
	return all
}
