# Free workspace project admission

One active project is allowed without an active Team or Flex subscription. The control API and legacy console share a transaction-scoped workspace lock. Existing projects are not deleted or suspended. The dashboard uses `can_create_project` from the membership response and refreshes stale eligibility after a rejected request. This change does not enable shared event metering or alter the existing calendar-month billing contract. The production egress deployment command and database configuration remain unchanged.
