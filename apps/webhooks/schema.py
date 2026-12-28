from drf_spectacular.extensions import OpenApiAuthenticationExtension


class ProjectAPIKeyAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "apps.webhooks.authentication.ProjectAPIKeyAuthentication"
    name = "ProjectApiKey"

    def get_security_definition(self, auto_schema):
        return {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "whrk_<prefix>_<secret>",
            "description": "Project-scoped API key issued by Webhook Reliability API.",
        }


class ProjectResourceAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "apps.api_keys.project_access.ProjectResourceAuthentication"
    name = "ScopedProjectResourceKey"

    def get_security_definition(self, auto_schema):
        return {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "whrks_<prefix>_<secret>",
            "description": "Exact project and operation-scoped resource credential.",
        }
