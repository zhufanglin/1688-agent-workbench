export function filterConversations(conversations, query) {
  const normalized = query.trim().toLocaleLowerCase('zh-CN');
  if (!normalized) return conversations;
  return conversations.filter((conversation) => {
    const haystack = `${conversation.title || ''} ${conversation.last_message_preview || ''}`.toLocaleLowerCase('zh-CN');
    return haystack.includes(normalized);
  });
}

function localDayKey(value) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  return `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;
}

export function groupConversations(conversations, now = new Date()) {
  const todayKey = localDayKey(now);
  const yesterday = new Date(now);
  yesterday.setDate(now.getDate() - 1);
  const yesterdayKey = localDayKey(yesterday);
  const groups = [
    { label: '今天', items: [] },
    { label: '昨天', items: [] },
    { label: '更早', items: [] },
  ];
  conversations.forEach((conversation) => {
    const key = localDayKey(conversation.updated_at);
    if (key === todayKey) groups[0].items.push(conversation);
    else if (key === yesterdayKey) groups[1].items.push(conversation);
    else groups[2].items.push(conversation);
  });
  return groups.filter((group) => group.items.length > 0);
}

export function formatConversationTime(value, now = new Date()) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  const difference = Math.max(0, now.getTime() - date.getTime());
  if (difference < 60_000) return '刚刚';
  if (difference < 3_600_000) return `${Math.floor(difference / 60_000)} 分钟前`;
  if (localDayKey(date) === localDayKey(now)) return `${Math.floor(difference / 3_600_000)} 小时前`;
  return `${date.getMonth() + 1}月${date.getDate()}日`;
}
