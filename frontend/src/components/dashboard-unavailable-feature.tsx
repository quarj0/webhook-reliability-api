/** No probe or mutation: capability availability must come from the public contract. */
export function DashboardUnavailableFeature({ children }: { children: string }) {
  return <span className="hs-feature-unavailable" aria-label={"Unavailable: " + children}>Unavailable</span>;
}
