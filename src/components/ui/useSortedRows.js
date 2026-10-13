import React, { useMemo, useState } from 'react';

export function useSortedRows(rows, searchableFields, initialSort = { field: '', direction: 'asc' }, pageSize = 5) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('all');
  const [sort, setSort] = useState(initialSort);
  const [page, setPage] = useState(1);
  const onSort = (field) => { setSort((current) => ({ field, direction: current.field === field && current.direction === 'asc' ? 'desc' : 'asc' })); setPage(1); };
  const derived = useMemo(() => {
    const term = query.trim().toLowerCase();
    let result = rows.filter((row) => !term || searchableFields.some((field) => String(row[field] ?? '').toLowerCase().includes(term)));
    if (filter !== 'all') result = result.filter((row) => row.status === filter || row.scene === filter || row.type === filter);
    if (sort.field) result = [...result].sort((a, b) => {
      const av = a[sort.field]; const bv = b[sort.field];
      const comparison = typeof av === 'number' ? av - bv : String(av).localeCompare(String(bv), 'zh-CN');
      return sort.direction === 'asc' ? comparison : -comparison;
    });
    return result;
  }, [rows, query, filter, sort, searchableFields]);
  const pages = Math.max(1, Math.ceil(derived.length / pageSize));
  const safePage = Math.min(page, pages);
  const pageRows = derived.slice((safePage - 1) * pageSize, safePage * pageSize);
  return { query, setQuery: (value) => { setQuery(value); setPage(1); }, filter, setFilter: (value) => { setFilter(value); setPage(1); }, sort, onSort, page: safePage, setPage, pages, pageRows, total: derived.length };
}
