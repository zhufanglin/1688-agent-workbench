import React from 'react';

export function PageHeader({ eyebrow, title, description, actions, children }) {
  return (
    <header className="page-header" data-od-id="page-header">
      <div>
        {eyebrow ? <p className="eyebrow">{eyebrow}</p> : null}
        <h1 data-od-id="page-title">{title}</h1>
        {description ? <p className="page-description">{description}</p> : null}
      </div>
      {actions ? <div className="page-actions">{actions}</div> : null}
      {children}
    </header>
  );
}
