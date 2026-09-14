from rest_framework.throttling import SimpleRateThrottle


class ProjectRateThrottle(SimpleRateThrottle):
    scope = "project"

    def get_cache_key(self, request, view):
        auth = getattr(request, "auth", None)
        project_id = getattr(auth, "project_id", None)
        if project_id is None:
            return None

        return self.cache_format % {
            "scope": self.scope,
            "ident": str(project_id),
        }
