import React, { useEffect, useRef, useState } from 'react';
import Markdown from 'react-markdown';
import { ArrowUpRight, ChevronLeft, ChevronRight, FileText, X } from 'lucide-react';
import api from './http-api.js';

function FileGrid({ data }) {
  if (!data.rows.length) return <p className="preview-empty">There are no rows on this page.</p>;
  return <div className="preview-grid-scroll"><table className="preview-grid">
    <thead><tr><th scope="col">#</th>{Array.from({ length: data.columns }, (_, index) => <th key={index} scope="col">{String.fromCharCode(65 + index)}</th>)}</tr></thead>
    <tbody>{data.rows.map((row, index) => {
      const number = data.first + index;
      return <tr key={number} className={number === data.focus ? 'cited-row' : undefined}>
        <th scope="row">{number}</th>
        {Array.from({ length: data.columns }, (_, column) => <td key={column}>{row[column] ?? ''}</td>)}
      </tr>;
    })}</tbody>
  </table></div>;
}

function FilePreview({ data, name }) {
  switch (data.kind) {
    case 'frame':
      return <img className="preview-pdf" src={`data:image/jpeg;base64,${data.image}`} alt={`${name} at ${data.time}`} />;
    case 'transcript':
      return <div className="preview-paper" aria-label="Transcript">{data.segments.map((segment, index) =>
        <p key={index} className={segment.focus ? 'cited-line' : undefined}>
          <strong>{segment.time}</strong><br />{segment.text}
        </p>
      )}</div>;
    case 'image':
      return <img className="preview-pdf" src={`data:image/png;base64,${data.image}`} alt={name} />;
    case 'pdf':
      return <img className="preview-pdf" src={`data:image/png;base64,${data.image}`} alt={`${name}, page ${data.page}`} />;
    case 'markdown':
      return <div className="preview-paper markdown-preview"><Markdown skipHtml disallowedElements={['a']} unwrapDisallowed components={{ img: ({ alt }) => alt ? <span>{alt}</span> : null }}>{data.lines.join('\n')}</Markdown></div>;
    case 'text':
      return <div className="preview-text">{data.lines.map((line, index) => {
        const number = data.first + index;
        const [start, end] = data.focus;
        const cited = start != null && number >= start && number <= end;
        return <div key={number} className={cited ? 'cited-line' : undefined}><span aria-hidden="true">{number}</span><code>{line || ' '}</code></div>;
      })}</div>;
    case 'table':
      return <FileGrid data={data} />;
    case 'word':
      return <div className="preview-paper word-preview">{data.blocks.map((block, index) => {
        if (block.kind === 'table') return <React.Fragment key={index}>
          <FileGrid data={block} />
          {block.truncated && <small>Open the original file to see the complete table.</small>}
        </React.Fragment>;
        const Text = block.kind === 'heading' ? 'h3' : 'p';
        return <Text key={index} className={block.focus ? 'cited-line' : undefined}>{block.text}</Text>;
      })}</div>;
    default:
      return <p className="preview-empty">This document has no preview.</p>;
  }
}

export default function SourcePreview({ source, onClose, canDismiss, selected, canSelect, onToggleFile, downloadOriginal }) {
  const [data, setData] = useState(null);
  const [request, setRequest] = useState({ page: null, sheet: null });
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [openError, setOpenError] = useState('');
  const closeButton = useRef(null);
  const body = useRef(null);

  useEffect(() => { closeButton.current?.focus(); }, []);
  useEffect(() => {
    if (!canDismiss) return;
    const escape = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', escape);
    return () => window.removeEventListener('keydown', escape);
  }, [onClose, canDismiss]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError('');
    api.previewSource({ path: source.path, label: source.location, coordinates: source.coordinates, ...request })
      .then((preview) => {
        if (!active) return;
        setData(preview);
        body.current?.scrollTo({ top: 0 });
      })
      .catch((cause) => { if (active) { setData(null); setError(cause.message); } })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [source, request]);

  useEffect(() => {
    if (!data) return;
    const frame = requestAnimationFrame(() => {
      const hit = body.current?.querySelector('.cited-line, .cited-row');
      if (hit && body.current) body.current.scrollTop += hit.getBoundingClientRect().top - body.current.getBoundingClientRect().top - 20;
    });
    return () => cancelAnimationFrame(frame);
  }, [data]);

  const turn = (direction) => setRequest({ page: data.page + direction, sheet: data.sheet ?? null });
  return <aside id="source-preview" className="source-panel" aria-labelledby="source-title">
    <header className="source-panel-heading">
      <span className="source-panel-icon"><FileText size={19} strokeWidth={1.7} /></span>
      <div className="source-panel-title"><h2 id="source-title" title={source.name}>{source.name}</h2><span>{source.location || 'File preview'}</span></div>
      <button className="icon-button" ref={closeButton} type="button" title="Close file preview" aria-label="Close file preview" onClick={onClose}><X size={18} /></button>
    </header>
    {!!data?.sheets?.length && <div className="preview-sheets" role="group" aria-label="Worksheets">
      {data.sheets.map((sheet) => <button key={sheet} type="button" disabled={loading} aria-pressed={sheet === data.sheet}
        onClick={() => { if (sheet !== data.sheet) setRequest({ page: 1, sheet }); }}>{sheet}</button>)}
    </div>}
    <div ref={body} className="source-panel-body" aria-busy={loading}>
      {loading ? <p className="preview-empty" role="status">Loading file preview…</p> : data ? <>
        <FilePreview data={data} name={source.name} />
        {data.truncated && <p className="preview-note">Some content is shortened in this preview.</p>}
      </> : <>
        {error && <p className="modal-alert" role="alert">{error}</p>}
        {source.excerpt && <section className="preview-fallback"><h3>Cited passage</h3><blockquote className="excerpt">{source.excerpt}</blockquote></section>}
      </>}
    </div>
    {data && (data.page > 1 || data.has_next || data.kind === 'pdf') && <div className="preview-pager" aria-label="Preview navigation">
      <button type="button" className="icon-button" aria-label="Previous preview page" disabled={loading || data.page === 1} onClick={() => turn(-1)}><ChevronLeft size={17} /></button>
      <span>Page {data.page}{data.pages != null ? ` of ${data.pages}` : ''}</span>
      <button type="button" className="icon-button" aria-label="Next preview page" disabled={loading || !data.has_next} onClick={() => turn(1)}><ChevronRight size={17} /></button>
    </div>}
    <footer className="source-panel-footer">
      {openError && <p className="modal-alert" role="alert">{openError}</p>}
      <button type="button" className="secondary" aria-pressed={selected} disabled={!selected && (!canSelect || !data)}
        title={!canSelect && !selected ? 'Remove a selected file to add another.' : undefined} onClick={onToggleFile}>
        {selected ? 'Remove from chat' : 'Use in chat'}
      </button>
      <button type="button" className="secondary" onClick={() => {
        setOpenError('');
        api.openSource(source.path).catch((cause) => setOpenError(cause.message));
      }}>{downloadOriginal ? 'Download original file' : 'Open original file'} <ArrowUpRight size={15} /></button>
    </footer>
  </aside>;
}
