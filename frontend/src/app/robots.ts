import type { MetadataRoute } from "next";

const siteOrigin = "https://hookstride.com";

export default function robots(): MetadataRoute.Robots {
  const deploymentOrigin =
    process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN || siteOrigin;

  if (deploymentOrigin !== siteOrigin) {
    return {
      rules: { userAgent: "*", allow: "/" },
    };
  }

  return {
    rules: {
      userAgent: "*",
      allow: "/",
      disallow: [
        "/api/",
        "/app/invitations/accept",
        "/dashboard",
        "/login",
        "/mfa",
      ],
    },
    sitemap: new URL("/sitemap.xml", siteOrigin).toString(),
  };
}
