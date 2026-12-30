import type { MetadataRoute } from "next";

const siteOrigin = "https://hookstride.com";

export default function robots(): MetadataRoute.Robots {
  const deploymentOrigin =
    process.env.HOOKSTRIDE_PUBLIC_SITE_ORIGIN || siteOrigin;

  if (deploymentOrigin !== siteOrigin) {
    return {
      // Do not invite crawlers to index the separate development Worker.
      rules: { userAgent: "*", disallow: "/" },
    };
  }

  return {
    rules: {
      userAgent: "*",
      allow: "/",
      disallow: [
        "/api/",
        "/account/",
        "/app/",
        "/dashboard",
        "/login",
        "/mfa",
      ],
    },
    sitemap: new URL("/sitemap.xml", siteOrigin).toString(),
  };
}
