package main

import "testing"

func TestValidateWorkerRoutes(t *testing.T) {
	const header = "Iface Destination Gateway Flags RefCnt Use Metric Mask MTU Window IRTT\n"
	const internal = "eth0 000EF00A 00000000 0001 0 0 0 00FFFFFF 0 0 0\n"
	const defaultV4 = "eth1 00000000 010B000A 0003 0 0 0 00000000 0 0 0\n"
	const routeV6 = "00000000000000000000000000000000 00 00000000000000000000000000000000 00 00000000000000000000000000000000 ffffffff 00000001 00000000 "
	for _, tc := range []struct {
		name, v4, v6 string
		blocked      bool
	}{
		{"internal bridges", header + internal, routeV6 + "00200201 lo", false},
		{"IPv4 default", header + internal + defaultV4, "", true},
		{"IPv6 default", header + internal, routeV6 + "00000003 eth1", true},
		{"invalid IPv4 table", "unreadable", "", true},
		{"invalid IPv6 table", header + internal, "unreadable", true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if err := validateWorkerRoutes(tc.v4, tc.v6); (err != nil) != tc.blocked {
				t.Fatalf("validateWorkerRoutes = %v, blocked = %v", err, tc.blocked)
			}
		})
	}
}
