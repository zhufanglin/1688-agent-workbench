const pages = new Set(['/dashboard', '/files', '/listing', '/agent', '/confirmations', '/usage', '/collector', '/creative-studio', '/tasks']);

// Only the current HTTP turn may request navigation; never replay history or prose.
export function applyAssistantAction(action, location = window.location) {
  if (action?.type === 'studio_handoff' && /^[a-f0-9]{32}$/.test(action.id || '')) {
    location.hash = `#/creative-studio?handoff=${action.id}`;
    return true;
  }
  if (action?.type !== 'navigate' || !pages.has(action.path)) return false;
  location.hash = `#${action.path}`;
  return true;
}
