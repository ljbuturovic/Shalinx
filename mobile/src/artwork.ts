// AudD's lis.tn links expose cover art through a bare `thumb` query parameter.
export function artworkUrl(link: string | null): string | null {
  if (!link) return null;
  try {
    const url = new URL(link);
    if (url.protocol !== 'https:' || url.hostname !== 'lis.tn' || !url.pathname.replaceAll('/', ''))
      return null;
    return `${url.origin}${url.pathname}${url.search ? `${url.search}&thumb` : '?thumb'}`;
  } catch { return null; }
}
