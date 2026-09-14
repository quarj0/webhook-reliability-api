from drf_spectacular.extensions import OpenApiAuthenticationExtension


class ControlPlaneTokenAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "apps.controlplane.authentication.ControlPlaneTokenAuthentication"
    name = "ControlPlaneToken"

    def get_security_definition(self, auto_schema):
        return {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "whrctl_<prefix>_<secret>",
            "description": "Dashboard/control-plane bearer token.",
        }


class RapidAPIAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "apps.controlplane.authentication.RapidAPIAuthentication"
    name = "RapidAPIProxy"

    def get_security_definition(self, auto_schema):
        return {
            "type": "apiKey",
            "in": "header",
            "name": "X-RapidAPI-Proxy-Secret",
            "description": (
                "Injected by the RapidAPI Runtime. API consumers normally do not set this header."
            ),
        }
