import type { MetadataRoute } from "next";

import { SITE_URL } from "@/lib/marketing-content";

export default function robots(): MetadataRoute.Robots {
  return {
    rules: {
      userAgent: "*",
      allow: "/",
      disallow: [
        "/dashboard",
        "/platform-admin",
        "/settings",
        "/companies",
        "/connectors",
        "/subscription",
        "/users",
        "/login",
        "/register",
        "/reset-password",
        "/forgot-password",
        "/verify-email",
        "/accept-invite",
        "/documents/bank-statements",
        "/masters",
        "/sync",
      ],
    },
    sitemap: `${SITE_URL}/sitemap.xml`,
    host: SITE_URL,
  };
}
