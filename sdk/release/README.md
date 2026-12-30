# SDK-only source archives

Run this from a clean checkout of the reviewed commit:

```sh
python3 sdk/release/source_archives.py --commit "$(git rev-parse HEAD)" --out /tmp/hookstride-sdk-export
cd /tmp/hookstride-sdk-export
sha256sum --check SHA256SUMS
```

The output is one deterministic source archive for each MIT SDK. Git reads only
committed, explicitly allowlisted files under the eight SDK directories.
Unexpected files, Gitlinks, and symlinks are rejected. The independent CI job
checks the source export; each language's own CI remains the release gate for
its contract and package. New source files require deliberate allowlist review.
Do not publish the full monorepo, Git history, or build workspaces.

| SDK | First public delivery channel | Before publication |
| --- | --- | --- |
| Python | PyPI (`hookstride-sdk`) | Package-specific trusted publisher and verified install |
| Node.js (JavaScript/TypeScript) | npm (`@hookstride/node`) | Confirm npm scope ownership, enable publication, test packed import |
| Go | Public Go module | Approve SDK-only public origin, set matching module path, tag and test through the public Go proxy |
| PHP | Packagist | SDK-only public VCS repository with `composer.json` at its root, then verify a clean Composer install |
| Java | Maven Central | Verify namespace, stable release POM, sources/Javadoc, and GPG-signed artifacts |
| Rust | crates.io | Verify crate ownership/publisher, remove the source-only guard and test packaged consumer |
| Ruby | RubyGems | Verify gem ownership or pending publisher, set approved release version and RubyGems push host |
| C++ | CMake source release, then Conan Center or vcpkg if desired | Host the verified SDK-only source archive; validate a clean consumer build; submit and test any registry recipe separately |

An archive or a green source check is not a public registry release. Keep browser
JavaScript as a same-origin example, not a SDK that exposes server-side delivery keys.

## Node.js candidate dry run

The source-archive CI validates a publish-shaped `@hookstride/node` tarball
in an isolated temp directory with npm offline and lifecycle scripts disabled.
It runs the SDK tests, checks the package contents and installs the packed
distribution as a clean consumer. The working source keeps its `private`
guard; dry-run success does not reserve the npm name or prove write permission.

## Go public origin

Use an SDK-only public repository such as `github.com/quarj0/hookstride-go`
after the owner confirms the canonical repository. Extract only the verified
Go archive; set `module` in `go.mod` to that origin and update examples and
consumer imports. Run `go vet ./...` and `go test -race ./...` in the isolated
repository before tagging the approved version. Use a root tag such as
`v0.1.0`; the existing private monorepo module path is not a public install
target. Verify the exact module in a fresh consumer using the public Go proxy.
Never change the private monorepo's visibility to publish the SDK.
