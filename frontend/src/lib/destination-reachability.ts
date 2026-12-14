type DestinationReachabilityCapabilities = {
  destination_reachability?: boolean;
  destination_live_url_check?: boolean;
  destination_reachability_required?: boolean;
};

// Old servers used one flag for both enabling the check and requiring success.
export function destinationReachabilityCapabilities(project: DestinationReachabilityCapabilities) {
  return {
    available: (project.destination_live_url_check ?? project.destination_reachability) === true,
    required: (project.destination_reachability_required ?? project.destination_reachability) === true,
  };
}
