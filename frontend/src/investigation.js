export function sameFinding(cursor, source) {
  return cursor.id === source.analysis_id && cursor.section === source.section && cursor.number === source.number;
}

export function citedPosition(cursor, page, ref) {
  if (!ref || !sameFinding(cursor, ref) || !sameFinding(cursor, page)
    || ref.page !== cursor.evidencePage || ref.page !== page.page
    || !Number.isInteger(ref.position) || ref.position < 1 || ref.position > page.event_ids.length
    || page.event_ids[ref.position - 1] !== ref.event_id) return null;
  return ref.position;
}

// Each mounted finding owns a separate gate. Older replies can never replace newer selections.
export function latestRequest() {
  let current = 0;
  return {
    invalidate() { current++; },
    async run(task, accept, reject) {
      const request = ++current;
      try {
        const value = await task();
        if (current === request) accept(value);
      } catch (error) {
        if (current === request) reject(error);
      }
    },
  };
}
