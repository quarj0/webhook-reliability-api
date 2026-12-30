package main

import (
	"errors"
	"os"
	"strconv"
	"strings"
)

const (
	routeUp     = 0x1
	routeReject = 0x200
)

func checkWorkerNetwork() error {
	ipv4, err := os.ReadFile("/proc/net/route")
	if err != nil {
		return errors.New("could not inspect Go worker IPv4 routes")
	}
	ipv6, err := os.ReadFile("/proc/net/ipv6_route")
	if err != nil {
		return errors.New("could not inspect Go worker IPv6 routes")
	}
	return validateWorkerRoutes(string(ipv4), string(ipv6))
}

func validateWorkerRoutes(ipv4, ipv6 string) error {
	invalid := errors.New("could not parse Go worker network routes")
	external := errors.New("Go staging worker has a direct default route; remove its external network")
	header, entries, found := strings.Cut(ipv4, "\n")
	if !found || !strings.HasPrefix(header, "Iface") {
		return invalid
	}
	for _, line := range strings.Split(strings.TrimSpace(entries), "\n") {
		if line == "" {
			continue
		}
		fields := strings.Fields(line)
		if len(fields) < 8 {
			return invalid
		}
		flags, err := strconv.ParseUint(fields[3], 16, 32)
		if err != nil {
			return invalid
		}
		if fields[1] == "00000000" && fields[7] == "00000000" && flags&routeUp != 0 {
			return external
		}
	}
	for _, line := range strings.Split(strings.TrimSpace(ipv6), "\n") {
		if line == "" {
			continue
		}
		fields := strings.Fields(line)
		if len(fields) != 10 {
			return invalid
		}
		flags, err := strconv.ParseUint(fields[8], 16, 32)
		if err != nil {
			return invalid
		}
		if fields[0] == strings.Repeat("0", 32) && fields[1] == "00" &&
			flags&routeUp != 0 && flags&routeReject == 0 {
			return external
		}
	}
	return nil
}
