type DestinationReachabilityCapabilities = {
  destination_reachability?: boolean;
  destination_live_url_check?: boolean;
  destination_reachability_required?: boolean;
};

export function destinationReachabilityCapabilities(project: DestinationReachabilityCapabilities) {
  return {
    reachabilityAvailable: project.destination_live_url_check === true,
    // Preserve an explicit legacy proof requirement; it is not an advisory opt-in.
    reachabilityRequired: (project.destination_reachability_required ?? project.destination_reachability) === true,
  };
}
