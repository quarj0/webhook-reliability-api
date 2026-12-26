"""Exercise actual API upload, authentication, quota, and raster normalization."""

import struct
import zlib
from datetime import timedelta
from unittest.mock import patch
from uuid import UUID, uuid4

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.billing.models import WorkspaceEnterpriseContract
from apps.controlplane.account_erasure import purge_django
from apps.controlplane.models import AccountMembership, ControlToken, ProjectSubscription, UserMFA
from apps.customer_portal.logo_images import (
    MAX_LOGO_BYTES,
    PNG_SIGNATURE,
    InvalidLogo,
    canonical_logo,
)
from apps.customer_portal.models import PortalLogo
from apps.webhooks.models import Account, Endpoint, Project
from tests.enterprise_fixtures import enterprise_contract


def image_bytes(
    color="blue",
    *,
    size=(40, 25),
    mode="RGB",
    metadata=b"",
    raw=None,
    compressed=None,
    depth=8,
    interlace=0,
):
    width, height = size
    colors = {"blue": (0, 0, 255), "red": (255, 0, 0), "pink": (255, 192, 203)}
    pixel = bytes(colors[color] if isinstance(color, str) else color)
    header = struct.pack(
        ">IIBBBBB", width, height, depth, 6 if mode == "RGBA" else 2, 0, 0, interlace
    )
    if raw is None:
        raw = (b"\x00" + pixel * width) * height
    if compressed is None:
        compressed = zlib.compress(raw)
    return (
        PNG_SIGNATURE
        + png_chunk(b"IHDR", header)
        + metadata
        + png_chunk(b"IDAT", compressed)
        + png_chunk(b"IEND", b"")
    )


def png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


@override_settings(DASHBOARD_OPTIONAL_MFA=True)
class PortalLogoTests(TestCase):
    def setUp(self):
        cache.clear()
        self.account = Account.objects.create(name="Merchant", slug="merchant")
        self.project = Project.objects.create(account=self.account, name="Portal", slug="portal")
        self.paid = ProjectSubscription.objects.create(
            project=self.project,
            provider=ProjectSubscription.Provider.DIRECT,
            plan_code="flex",
            status=ProjectSubscription.Status.ACTIVE,
            metadata={"flex_credits": 5000},
        )
        self.actor = get_user_model().objects.create_user(username="merchant")
        UserMFA.objects.create(user=self.actor, enrollment_deferred=True)
        self.member = AccountMembership.objects.create(
            user=self.actor, account=self.account, role=AccountMembership.Role.OWNER
        )
        self.token, raw = ControlToken.issue(
            user=self.actor,
            name="Dashboard session",
            expires_at=timezone.now() + timedelta(hours=2),
            dashboard_without_mfa=True,
        )
        self.merchant = APIClient()
        self.merchant.credentials(HTTP_AUTHORIZATION="Bearer " + raw)
        self.origin = "https://merchant.example.com"
        self.base = f"/control/v2/projects/{self.project.pk}/portal/"
        self.customer = self.setup_portal(self.project)
        self.portal = "/control/v2/portal/"

    def setup_portal(self, project):
        base = f"/control/v2/projects/{project.pk}/"
        config = self.merchant.put(
            base + "portal/config/",
            {
                "brand_name": "Merchant",
                "accent_color": "#123456",
                "origins": [self.origin],
                "event_types": ["invoice.paid"],
            },
            format="json",
        )
        self.assertEqual(config.status_code, 200, config.data)
        endpoint = Endpoint.objects.create(
            project=project,
            name="Receiver",
            url="https://receiver.example.com/hook",
        )
        binding = self.merchant.post(
            base + "portal/bindings/",
            {"destination_id": str(endpoint.pk), "customer_reference": "customer-1"},
            format="json",
        )
        self.assertEqual(binding.status_code, 201, binding.data)
        session = self.merchant.post(
            base + "portal-sessions/",
            {
                "binding_id": binding.data["id"],
                "origin": self.origin,
                "scopes": ["events:read"],
            },
            format="json",
        )
        self.assertEqual(session.status_code, 201, session.data)
        client = APIClient()
        client.credentials(
            HTTP_AUTHORIZATION="Bearer " + session.data["token"],
            HTTP_ORIGIN=self.origin,
        )
        return client

    def upload(self, value=None, *, content_type="image/png", path=None):
        return self.merchant.put(
            path or self.base + "logo/",
            image_bytes() if value is None else value,
            content_type=content_type,
        )

    def test_decoder_error_never_exposes_internal_exception(self):
        original = self.upload().data["logo_revision"]
        with patch(
            "apps.customer_portal.logo_views.canonical_logo",
            side_effect=InvalidLogo("Synthetic internal decoder secret; traceback fixture"),
        ):
            denied = self.upload(image_bytes("red"))
        self.assertEqual(denied.status_code, 400)
        self.assertNotIn(b"Synthetic internal decoder secret", denied.content)
        self.assertNotIn(b"traceback fixture", denied.content)
        self.assertIn(b"valid 8-bit RGB or RGBA PNG", denied.content)
        self.assertEqual(PortalLogo.objects.get().revision, UUID(original))

    def test_upload_replace_delete_and_authenticated_versioned_reads(self):
        original = image_bytes(
            (0, 128, 255, 128),
            mode="RGBA",
            metadata=png_chunk(b"tEXt", b"Comment\x00private embedded text"),
        )
        uploaded = self.upload(original)
        self.assertEqual(uploaded.status_code, 200, uploaded.data)
        revision = uploaded.data["logo_revision"]
        self.assertEqual((uploaded.data["width"], uploaded.data["height"]), (40, 25))
        self.assertEqual(PortalLogo.objects.count(), 1)
        self.assertEqual(self.merchant.get(self.base + "config/").data["logo_revision"], revision)
        self.assertEqual(
            self.customer.get(self.portal + "session/").data["logo_revision"], revision
        )
        for client, path in (
            (self.merchant, self.base),
            (self.customer, self.portal),
        ):
            response = client.get(path + f"logo/{revision}/")
            self.assertEqual(response.status_code, 200, response.content)
            self.assertEqual(response["Content-Type"], "image/png")
            self.assertIn("no-store", response["Cache-Control"])
            self.assertEqual(response["X-Content-Type-Options"], "nosniff")
            self.assertNotEqual(response.content, original)
            self.assertNotIn(b"private embedded text", response.content)
            self.assertEqual(response.content, image_bytes((0, 128, 255, 128), mode="RGBA"))
            self.assertNotIn(b"Comment", response.content)
        self.assertEqual(
            self.upload(original).data["logo_revision"],
            revision,
            "Retrying identical raster bytes preserves the version",
        )
        replaced = self.upload(image_bytes("red"))
        self.assertEqual(replaced.status_code, 200, replaced.data)
        new_revision = replaced.data["logo_revision"]
        self.assertNotEqual(revision, new_revision)
        self.assertEqual(PortalLogo.objects.count(), 1)
        self.assertEqual(self.customer.get(self.portal + f"logo/{revision}/").status_code, 404)
        self.assertEqual(self.customer.get(self.portal + f"logo/{new_revision}/").status_code, 200)
        self.assertEqual(self.merchant.delete(self.base + "logo/").status_code, 204)
        self.assertIsNone(self.customer.get(self.portal + "session/").data["logo_revision"])
        self.assertEqual(self.customer.get(self.portal + f"logo/{new_revision}/").status_code, 404)
        self.assertFalse(PortalLogo.objects.exists())

    def test_only_current_paid_flex_team_custom_and_downgrade_suppression(self):
        revision = self.upload().data["logo_revision"]
        path = self.portal + f"logo/{revision}/"
        self.paid.status = ProjectSubscription.Status.CANCELLED
        self.paid.save(update_fields=["status"])
        with self.settings(HOOKSTRIDE_COMMERCIAL_ENTITLEMENTS_ENABLED=False):
            self.assertIsNone(self.customer.get(self.portal + "session/").data["logo_revision"])
            self.assertIsNone(self.merchant.get(self.base + "config/").data["logo_revision"])
            self.assertEqual(self.customer.get(path).status_code, 404)
            self.assertEqual(self.merchant.get(self.base + f"logo/{revision}/").status_code, 404)
            denied = self.upload()
            self.assertEqual(denied.status_code, 403)
            self.assertEqual(denied.data["code"], "PLAN_FEATURE_REQUIRED")
        self.assertEqual(PortalLogo.objects.get(account=self.account).revision, UUID(revision))
        self.paid.status = ProjectSubscription.Status.ACTIVE
        self.paid.plan_code = "team"
        self.paid.current_period_end = None
        self.paid.save(update_fields=["status", "plan_code", "current_period_end"])
        # A direct Team record without a current paid period is not proof.
        self.assertEqual(self.customer.get(path).status_code, 404)
        self.paid.current_period_end = timezone.now() + timedelta(days=1)
        self.paid.save(update_fields=["current_period_end"])
        self.assertEqual(self.customer.get(path).status_code, 200)
        self.paid.current_period_end = timezone.now() - timedelta(seconds=1)
        self.paid.save(update_fields=["current_period_end"])
        self.assertEqual(self.customer.get(path).status_code, 404)
        self.paid.plan_code = "flex"
        self.paid.save(update_fields=["plan_code"])
        self.assertEqual(self.customer.get(path).status_code, 404)
        custom = enterprise_contract(self.account)
        self.assertEqual(self.customer.get(path).status_code, 200)
        custom.status = WorkspaceEnterpriseContract.Status.REVOKED
        custom.save(update_fields=["status"])
        self.assertEqual(self.customer.get(path).status_code, 404)
        # Free deletion remains available for privacy, but not Free upload.
        self.assertEqual(self.merchant.delete(self.base + "logo/").status_code, 204)
        self.assertFalse(PortalLogo.objects.exists())

    def test_raster_validation_rejects_bad_content_bounds_and_animations(self):
        malformed = image_bytes()[:-5]
        too_big_dimensions = image_bytes(size=(513, 1))
        animation = image_bytes(metadata=png_chunk(b"acTL", struct.pack(">II", 2, 0)))
        for value in (
            b"<svg xmlns='http://www.w3.org/2000/svg'><script/></svg>",
            b"<html>not an image</html>",
            b"https://example.com/private-logo.png",
            b"GIF89a",
            malformed,
            too_big_dimensions,
            animation,
            image_bytes() + b"<script>trailing content</script>",
        ):
            with self.subTest(value=value[:20]):
                response = self.upload(value)
                self.assertEqual(response.status_code, 400, response.content)
        oversized = self.upload(b"x" * (MAX_LOGO_BYTES + 1))
        self.assertEqual(oversized.status_code, 413)
        self.assertFalse(PortalLogo.objects.exists())
        # Compressed metadata is stripped before decoding: no text/ICC expansion.
        valid = image_bytes()
        chunk = png_chunk(b"zTXt", b"comment\x00\x00" + zlib.compress(b"x" * (2 * 1024 * 1024)))
        with_metadata = valid[:-12] + chunk + valid[-12:]
        result = self.upload(with_metadata)
        self.assertEqual(result.status_code, 200, result.content)
        self.assertNotIn(b"zTXt", bytes(PortalLogo.objects.get().png))

    def test_png_only_and_reencoded_byte_bound(self):
        result = self.upload()
        self.assertEqual(result.status_code, 200, result.content)
        row = PortalLogo.objects.get()
        jpeg = b"\xff\xd8\xffunsupported"
        self.assertEqual(self.upload(jpeg, content_type="image/jpeg").status_code, 415)
        self.assertEqual(
            self.upload(jpeg, content_type="application/octet-stream").status_code, 400
        )
        replacement = image_bytes("red")
        with patch(
            "apps.customer_portal.logo_images.zlib.compress", return_value=b"x" * MAX_LOGO_BYTES
        ):
            denied = self.upload(replacement)
        self.assertEqual(denied.status_code, 400, denied.content)
        self.assertEqual(PortalLogo.objects.get().revision, row.revision)

    def test_png_malformed_and_bounded_streams(self):
        raw = b"\x00" + b"\x00" * 3
        valid = image_bytes(size=(1, 1), raw=raw)
        header_end = 33
        idat_end = len(valid) - 12
        for invalid in (
            image_bytes(size=(1, 1), raw=raw + b"x"),
            image_bytes(size=(1, 1), raw=raw[:-1]),
            image_bytes(size=(1, 1), raw=b"\x05" + raw[1:]),
            image_bytes(size=(1, 1), raw=raw + b"x" * (2 * 1024 * 1024)),
            image_bytes(size=(1, 1), compressed=zlib.compress(raw) + zlib.compress(raw)),
            image_bytes(size=(1, 1), compressed=zlib.compress(raw)[:-1]),
            image_bytes(size=(1, 1), compressed=zlib.compress(raw) + b"junk"),
            image_bytes(depth=16),
            image_bytes(interlace=1),
            valid[:29] + bytes([valid[29] ^ 1]) + valid[30:],
            valid[:header_end]
            + png_chunk(b"IDAT", b"")
            + png_chunk(b"tEXt", b"ok")
            + valid[header_end:],
            valid[:header_end] + png_chunk(b"ABCD", b"") + valid[header_end:],
            valid[:header_end] + png_chunk(b"abcD", b"") + valid[header_end:],
            valid[:header_end] + png_chunk(b"PLTE", b"rgb") + valid[header_end:],
            valid[:idat_end] + png_chunk(b"IDAT", b"junk") + valid[idat_end:],
        ):
            with self.subTest(size=len(invalid)), self.assertRaises(InvalidLogo):
                canonical_logo(invalid)
        raw = b"".join(bytes([f, 0, 0, 0]) for f in range(5))
        filtered = image_bytes(size=(1, 5), raw=raw)
        self.assertEqual(canonical_logo(filtered), (filtered, 1, 5))
        canonical, w, h = canonical_logo(image_bytes(size=(512, 512)))
        self.assertEqual((w, h), (512, 512))
        self.assertLessEqual(len(canonical), MAX_LOGO_BYTES)

    def test_scope_across_workspaces_and_different_projects_in_same_workspace(self):
        revision = self.upload().data["logo_revision"]
        other_project = Project.objects.create(account=self.account, name="Other", slug="other")
        other_customer = self.setup_portal(other_project)
        self.assertEqual(
            other_customer.get(self.portal + "session/").data["logo_revision"], revision
        )
        other_base = f"/control/v2/projects/{other_project.pk}/portal/"
        self.assertEqual(self.merchant.get(other_base + f"logo/{revision}/").status_code, 200)
        foreign = Account.objects.create(name="Foreign", slug="foreign")
        foreign_project = Project.objects.create(
            account=foreign,
            name="Foreign",
            slug="foreign",
        )
        # Paid authority in another workspace and guessing a version cannot cross scope.
        enterprise_contract(foreign)
        foreign_logo = PortalLogo.objects.create(
            account=foreign,
            png=image_bytes("pink"),
            width=40,
            height=25,
        )
        foreign_path = f"/control/v2/projects/{foreign_project.pk}/portal/logo/"
        self.assertEqual(self.upload(path=foreign_path).status_code, 404)
        self.assertEqual(
            self.merchant.get(foreign_path + f"{foreign_logo.revision}/").status_code, 404
        )
        self.assertEqual(
            self.customer.get(self.portal + f"logo/{foreign_logo.revision}/").status_code, 404
        )
        self.assertEqual(
            self.merchant.get(self.base + f"logo/{foreign_logo.revision}/").status_code, 404
        )
        self.assertEqual(self.customer.get(self.portal + f"logo/{uuid4()}/").status_code, 404)
        self.assertEqual(PortalLogo.objects.count(), 2)

        # Even the same person owning both workspaces does not give a customer
        # session authority over the other workspace's branding.
        AccountMembership.objects.create(
            user=self.actor, account=foreign, role=AccountMembership.Role.OWNER
        )
        foreign_customer = self.setup_portal(foreign_project)
        self.assertEqual(
            foreign_customer.get(self.portal + "session/").data["logo_revision"],
            str(foreign_logo.revision),
        )
        self.assertEqual(foreign_customer.get(self.portal + f"logo/{revision}/").status_code, 404)
        self.assertEqual(
            foreign_customer.get(self.portal + f"logo/{foreign_logo.revision}/").status_code, 200
        )
        self.assertEqual(
            self.customer.get(self.portal + f"logo/{foreign_logo.revision}/").status_code, 404
        )

    def test_workspace_erasure_cascades_logo_without_touching_other_workspace(self):
        self.assertEqual(self.upload().status_code, 200)
        other = Account.objects.create(name="Other", slug="other")
        other_logo = PortalLogo.objects.create(
            account=other,
            png=image_bytes(),
            width=40,
            height=25,
        )
        purge_django(self.actor, [self.account.pk], [self.project.pk])
        self.assertEqual(PortalLogo.objects.count(), 1)
        self.assertEqual(PortalLogo.objects.get().revision, other_logo.revision)

    def test_customer_auth_origin_revocation_and_merchant_role(self):
        revision = self.upload().data["logo_revision"]
        path = self.portal + f"logo/{revision}/"
        self.assertEqual(APIClient().get(path).status_code, 401)
        self.assertEqual(self.merchant.get(path).status_code, 401)
        credentials = self.customer._credentials.copy()
        self.customer.credentials(**{**credentials, "HTTP_ORIGIN": "https://foreign.example.com"})
        self.assertEqual(self.customer.get(path).status_code, 401)
        self.customer.credentials(**credentials)
        self.member.role = AccountMembership.Role.VIEWER
        self.member.save(update_fields=["role"])
        self.assertGreaterEqual(self.customer.get(path).status_code, 400)
        self.assertGreaterEqual(self.upload().status_code, 400)
        self.member.role = AccountMembership.Role.OWNER
        self.member.save(update_fields=["role"])
        self.token.revoke()
        self.assertEqual(self.customer.get(path).status_code, 401)

    def test_database_single_logo_and_hard_byte_dimension_fences(self):
        self.assertEqual(self.upload().status_code, 200)
        with self.assertRaises(IntegrityError), transaction.atomic():
            PortalLogo.objects.create(account=self.account, png=b"x", width=1, height=1)
        for values in (
            {"png": b""},
            {"png": b"x" * (MAX_LOGO_BYTES + 1)},
            {"width": 513},
            {"height": 0},
        ):
            with (
                self.subTest(fields=list(values)),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                PortalLogo.objects.filter(account=self.account).update(**values)
