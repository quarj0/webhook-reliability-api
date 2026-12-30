import { fetchPublicSourceCatalog } from '@/lib/backend';
import { parsePublicSourceCatalog } from '@/lib/public-source-catalog';

const headers = { 'Cache-Control': 'no-store' };
const unavailable = () => Response.json({ detail: 'Source catalog is unavailable.' }, { status: 503, headers });

export async function GET() {
  try {
    const response = await fetchPublicSourceCatalog();
    if (response.status !== 200 || response.headers.get('content-type')?.split(';')[0]?.trim().toLowerCase() !== 'application/json') {
      return unavailable();
    }
    const sources = parsePublicSourceCatalog(await response.json());
    return sources ? Response.json({ sources }, { headers }) : unavailable();
  } catch {
    return unavailable();
  }
}
