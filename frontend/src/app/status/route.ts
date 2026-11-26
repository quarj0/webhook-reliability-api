// Preserve legacy bookmarks without maintaining a second public status page.
export function GET() {
  return new Response(null, {
    status: 308,
    headers: { Location: "https://status.hookstride.com/" },
  });
}

export const HEAD = GET;
