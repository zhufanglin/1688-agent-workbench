export function isNearBottom(element, threshold = 96) {
  return element.scrollHeight - element.clientHeight - element.scrollTop <= threshold;
}
