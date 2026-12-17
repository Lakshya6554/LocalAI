import React, { useEffect, useState } from 'react';
import { Check, Download } from 'lucide-react';
import api from './http-api.js';

function size(bytes) {
  if (bytes == null) return '';
  return bytes < 1e9 ? `${Math.round(bytes / 1e6)} MB` : `${(bytes / 1e9).toFixed(1)} GB`;
}

function SetupRow({ title, detail, ready, action, progress, error }) {
  const percent = progress?.fraction == null ? undefined : Math.floor(progress.fraction * 100);
  return <li className="setup-row">
    <span className={`setup-check${ready ? ' done' : ''}`} aria-hidden="true">{ready && <Check size={15} strokeWidth={2.7} />}</span>
    <div className="setup-row-copy">
      <h2>{title}</h2>
      {detail && <p>{detail}</p>}
      {progress && <div className="setup-progress">
        <span role="status">{progress.label}</span>
        <progress aria-label={title + ' progress'} max={100} value={percent} />
        {percent != null && <span>{percent}%</span>}
      </div>}
      {error && <p className="setup-error" role="alert">{error}</p>}
    </div>
    {ready ? <span className="setup-ready">Ready</span> : action}
  </li>;
}

export default function FirstLaunch({ brand, children }) {
  const [state, setState] = useState(null);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const complete = state?.complete ?? false;

  useEffect(() => {
    if (!api.setupStatus || complete) return;
    let active = true;
    let timer;
    async function poll() {
      try {
        const snapshot = await api.setupStatus();
        if (active) { setState(snapshot); setError(''); }
      } catch (cause) {
        if (active) setError(cause.message);
      } finally {
        if (active) timer = setTimeout(poll, 400);
      }
    }
    poll();
    return () => { active = false; clearTimeout(timer); };
  }, [complete]);

  async function request(action) {
    setPending(true);
    try {
      setState(await (action === 'cancel' ? api.cancelSetup() : api.runSetup(action)));
      setError('');
    } catch (cause) { setError(cause.message); }
    finally { setPending(false); }
  }

  if (!api.setupStatus || complete) return children;
  const { device, runtime, search, chat, checked, busy, ready, progress } = state ?? {};
  const working = pending || busy;
  const actionable = !working && checked;
  const failure = state?.error;
  const rowStatus = (stage) => ({
    progress: progress?.stage === stage ? progress : null,
    error: failure?.stage === stage ? failure.message : null,
  });
  const button = (stage, label, enabled = actionable) => <button type="button" className="secondary setup-row-button" onClick={() => request(stage)} disabled={!enabled}>
    {label === 'Download' && <Download size={17} />}
    {failure?.stage === stage ? 'Retry' : label}
  </button>;
  const deviceDetail = device && [
    device.architecture, `${Math.round(device.memory / 1024 ** 3)} GB memory`,
    device.free != null && `${size(device.free)} free for workspace`,
    device.chatFree != null && device.chatFree !== device.free && `${size(device.chatFree)} free for Ollama`,
  ].filter(Boolean).join(' · ');
  const missing = [
    !runtime?.ready && !runtime?.installed && runtime?.size,
    !search?.ready && search?.size,
    !chat?.installed && chat?.size,
  ].filter(Boolean);
  const total = missing.reduce((sum, bytes) => sum + bytes, 0);
  const modelDetails = (item) => [item?.model, item?.size ? size(item.size) : item?.model && !item.ready ? 'Size varies' : null].filter(Boolean).join(' · ');

  return <div className={`setup-screen ${api.platform === 'darwin' ? 'darwin' : ''}`}>
    <header className="setup-brand drag-area">{brand}<span>LocalAI</span></header>
    <main className="setup-content">
      <h1>Set up LocalAI</h1>
      <p className="setup-intro">Prepare the local models for this computer, then start chatting with your files.</p>
      {error && <p className="setup-error" role="alert">{error}</p>}
      <ol className="setup-list">
        <SetupRow title="Device check" detail={deviceDetail} ready={checked && failure?.stage !== 'check'} {...rowStatus('check')} />
        <SetupRow title="Local runtime" detail={runtime?.ready || runtime?.installed ? 'Ollama detected' : ['Ollama', size(runtime?.size)].filter(Boolean).join(' · ')}
          ready={runtime?.ready} action={button('runtime', runtime?.installed ? 'Start' : 'Install')} {...rowStatus('runtime')} />
        <SetupRow title="Search model" detail={modelDetails(search)} ready={search?.ready} action={button('search', 'Download')} {...rowStatus('search')} />
        <SetupRow title="Chat model" detail={<>{modelDetails(chat)}{chat?.recommended && <span className="setup-recommendation">Recommended</span>}</>}
          ready={chat?.ready} action={button('chat', chat?.installed ? 'Check' : 'Download', actionable && !!(runtime?.ready || runtime?.installed))} {...rowStatus('chat')} />
        <SetupRow title="Start LocalAI" detail={ready ? 'Runtime and models passed their checks' : 'Available after setup'} ready={ready} />
      </ol>
      {failure && !failure.stage && <p className="setup-error" role="alert">{failure.message}</p>}
      <footer className="setup-footer">
        <div className="setup-footer-info">
          {total > 0 && <span>About {size(total)} to download</span>}
          {!working && !ready && <button type="button" className="subtle" onClick={() => request('check')}>Check again</button>}
        </div>
        <div className="setup-actions">
          {busy && progress?.label !== 'Opening workspace…' && <button type="button" className="secondary" onClick={() => request('cancel')} disabled={pending}>Cancel</button>}
          <button type="button" className={ready ? 'primary' : 'secondary'} disabled={!ready || working} onClick={() => request('finish')}>Open workspace</button>
          {!ready && <button type="button" className="primary" disabled={!actionable} onClick={() => request('all')}>Download all and set up</button>}
        </div>
      </footer>
    </main>
  </div>;
}
