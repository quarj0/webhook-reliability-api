from drf_spectacular.extensions import OpenApiAuthenticationExtension


class ControlPlaneTokenAuthenticationScheme(OpenApiAuthenticationExtension):
    target_class = "apps.controlplane.authentication.ControlPlaneTokenAuthentication"
    name = "ControlPlaneToken"

    def get_security_definition(self, auto_schema):
        return {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "whrctl_<prefix>_<secret> or whrsam_<prefix>_<secret>",
            "description": "Dashboard/control-plane bearer token.",
        }
