import "server-only";

import { redirect } from "next/navigation";

import { djangoFetch } from "@/lib/backend";
import { sessionToken } from "@/lib/session";

export async function projectRequest(path: string) {
  const token = await sessionToken();
  if (!token) redirect("/login");
  const response = await djangoFetch(path, {}, token);
  if (response.status === 401 || response.status === 403) {
    if (response.status === 401) redirect("/login");
  }
  return response;
}
