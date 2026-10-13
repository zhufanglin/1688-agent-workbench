import React, { useEffect } from 'react';
export default function Login() {
  useEffect(() => { window.location.replace('/login.html'); }, []);
  return <main className="session-loading"><p>正在打开登录页…</p><a href="/login.html">进入登录页</a></main>;
}
