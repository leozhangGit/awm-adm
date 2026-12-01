/** Track unread ranges without hiding older originals when uploads arrive. */
export function attachmentPages() {
  let newest: number | null = null;
  let cursor: number | null = null;
  return {
    refresh(sequences: number[], next: number | null) {
      if (newest === null) cursor = next;
      else if (
        sequences.length &&
        Math.min(...sequences) > newest &&
        next !== null
      )
        cursor = Math.max(cursor ?? 0, next);
      if (sequences.length) newest = Math.max(newest ?? 0, ...sequences);
      return cursor;
    },
    loaded(next: number | null) {
      cursor = next;
      return cursor;
    },
  };
}
