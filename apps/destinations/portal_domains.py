import idna
import tldextract

PSL = tldextract.TLDExtract(
    cache_dir=None,
    suffix_list_urls=(),
    include_psl_private_domains=True,
)


def normalized_domain(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 253:
        raise ValueError("Invalid domain")
    if value != value.strip() or value.endswith(".") or any(char in value for char in "@/\\:*?#[]"):
        raise ValueError("Invalid domain")
    try:
        domain = idna.encode(value, uts46=True, std3_rules=True).decode("ascii").lower()
    except idna.IDNAError as exc:
        raise ValueError("Invalid domain") from exc
    labels = domain.split(".")
    if len(labels) < 2 or any(
        not label or any(char not in "abcdefghijklmnopqrstuvwxyz0123456789-" for char in label)
        for label in labels
    ):
        raise ValueError("Invalid domain")
    # Exact hostname only; private and ICANN public suffixes never qualify.
    extracted = PSL(domain)
    if not extracted.domain or not extracted.suffix:
        raise ValueError("Invalid domain")
    if len("_hookstride-portal." + domain) > 253:
        raise ValueError("Invalid domain")
    return domain
