# Incoming source connection policy

No plan limits the number of incoming source connections or charges per configured
source. Multiple distinct provider accounts may connect to one project, subject
to the provider's signing identity and setup/commissioning requirements. This
does not change project, destination, explicit custom routing rule, accepted
event credit, payload, rate, credential, or abuse controls. The provider registry
is not proof of live provider availability; unverified providers cannot be
activated merely because their names are catalogued.

For event-rule routing, one unfiltered default forwarding route per source can
reuse an existing active destination and does not consume custom routing-rule
capacity. Additional routes, conditions and filters still consume the applicable
custom routing-rule allowance. A source default cannot be duplicated. Converting it into a filtered or
conditional rule requires the appropriate plan entitlement and an available
custom-rule slot, and removes the source-default classification. Historic rows
retain their explicit count classification. A native source registered without a forwarding destination
remains paused until a valid route is installed and the source is resumed.

The API exposes the active connection count and a null capacity limit with an
explicit unlimited policy marker. Source and route inventories offer bounded
pages and exact source/route ID filters; large collections require pagination,
not a resource-count admission limit.
Billing capacity quotes also identify the source resource as unlimited, never
infer this meaning for unrelated null limits, and remain non-payable planning
evidence. Testing simulation retains its separate 1,024-record inventory safety
bound, independent of commercial plan. Its metadata-only route inventory allows
one unfiltered, untransformed default path per Testing source in addition to the
existing 100 custom-route inventory ceiling; this never sends real provider
traffic or affects Production. No new paid rate, credential or provider
activation is included.
