from rest_framework.throttling import SimpleRateThrottle

from .models import APIKey


class ProjectRateThrottle(SimpleRateThrottle):
    scope = "project"

    def get_cache_key(self, request, view):
        api_key = getattr(request, "auth", None)
        if not isinstance(api_key, APIKey):
            return None

        return self.cache_format % {
            "scope": self.scope,
            "ident": str(api_key.project_id),
        }
