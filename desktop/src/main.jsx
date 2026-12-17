import React, { useEffect, useId, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  AlertCircle, ArrowUp, ChevronDown, FileText, Folder,
  FolderPlus, FolderSearch, Layers3, ListTree, PanelLeftClose, PanelLeftOpen, Plus,
  RefreshCw, Search, Settings2, Square, X,
} from 'lucide-react';
import SourcePreview from './source-preview.jsx';
import FirstLaunch from './first-launch.jsx';
import { chatContext, MAX_FILES } from './chat-context.js';
import api from './http-api.js';
import './styles.css';

const prompts = [
  { label: 'Summarize a file', text: 'Summarize the main points in ', icon: FileText },
  { label: 'Find a detail', text: 'Find the details about ', icon: FolderSearch },
  { label: 'Compare documents', text: 'Compare the documents about ', icon: ListTree },
];

function Brand({ large = false }) {
  return <span className={large ? 'brand-mark brand-large' : 'brand-mark'} aria-hidden="true"><Layers3 size={large ? 27 : 19} strokeWidth={1.9} /></span>;
}

function IconButton({ icon: Icon, label, ...props }) {
  return <button type="button" className="icon-button" title={label} aria-label={label} {...props}><Icon size={18} strokeWidth={1.8} /></button>;
}

function Modal({ title, onClose, error, children }) {
  const ref = useRef(null);
  const titleId = useId();
  useEffect(() => {
    ref.current.showModal();
  }, []);
  return <dialog ref={ref} className="dialog" aria-labelledby={titleId} onCancel={onClose} onClick={(event) => { if (event.target === ref.current) onClose(); }}>
    <div className="dialog-inner">
      <header className="dialog-heading"><h2 id={titleId}>{title}</h2><IconButton icon={X} label="Close" onClick={onClose} /></header>
      {error && <div className="modal-alert" role="alert">{error}</div>}
      {children}
    </div>
  </dialog>;
}

function Sidebar({ collapsed, onToggle, threads, activeId, onNew, onSelect, onWorkspace, onSettings, state }) {
  const [filter, setFilter] = useState('');
  const search = useRef(null);
  useEffect(() => {
    const onShortcut = (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k' && !collapsed) {
        event.preventDefault();
        search.current?.focus();
      }
    };
    window.addEventListener('keydown', onShortcut);
    return () => window.removeEventListener('keydown', onShortcut);
  }, [collapsed]);
  if (collapsed) return null;
  const visible = threads.filter((thread) => thread.title.toLowerCase().includes(filter.trim().toLowerCase()));
  const count = state?.status.folders.length ?? 0;
  return <aside className="sidebar" aria-label="Conversations">
    <div className="sidebar-cap drag-area" />
    <div className="side-brand"><div><Brand /><span>LocalAI</span></div><IconButton icon={PanelLeftClose} label="Hide sidebar" onClick={onToggle} /></div>
    <button className="new-chat" onClick={onNew}><Plus size={20} /> New chat</button>
    <label className="history-search"><Search size={16} /><input ref={search} value={filter} onChange={(event) => setFilter(event.target.value)} aria-label="Search chats" placeholder="Search chats" /><kbd>{api.platform === 'darwin' ? '⌘ K' : 'Ctrl K'}</kbd></label>
    <div className="history">
      <h2>Recent chats</h2>
      {visible.map((thread) => <button key={thread.id} className={`thread ${activeId === thread.id ? 'selected' : ''}`} onClick={() => onSelect(thread.id)} title={thread.title}>{thread.title}</button>)}
      {visible.length === 0 && <p className="history-empty">{filter ? 'No matching chats' : 'Your conversations will appear here.'}</p>}
    </div>
    <div className="sidebar-footer">
      <button className="workspace-button" onClick={onWorkspace}>
        <span className="workspace-icon"><Folder size={17} /></span><span><strong>Workspace</strong><small>{count} {count === 1 ? 'folder' : 'folders'} · {state?.status.indexed ?? 0} indexed</small></span>
      </button>
      <IconButton icon={Settings2} label="Model settings" onClick={onSettings} />
    </div>
  </aside>;
}

function Workspace({ state, busy, mutate, onClose, error }) {
  const [chosenMount, setChosenMount] = useState('');
  const status = state?.status;
  const mounted = state?.mountedFolders;
  const available = mounted?.filter((candidate) => !status.folders.some((folder) =>
    candidate.path === folder.path || candidate.path.startsWith(`${folder.path}/`) || folder.path.startsWith(`${candidate.path}/`),
  ));
  const mount = available?.find((folder) => folder.path === chosenMount)?.path ?? available?.[0]?.path;
  return <Modal title="Workspace" onClose={onClose} error={error}>
    <p className="plain-muted workspace-path" title={state?.workspace}>{state?.workspace || 'Opening workspace…'}</p>
    <div className="workspace-actions">
      {mounted && <select className="mounted-folder" aria-label="Mounted folder" value={mount ?? ''} disabled={!!busy || !available.length}
        onChange={(event) => setChosenMount(event.target.value)}>
        {!available.length && <option value="">No more mounted folders</option>}
        {available.map((folder) => <option key={folder.path} value={folder.path}>{folder.name}</option>)}
      </select>}
      <button className="secondary" disabled={busy || !state || (!!mounted && !mount)} onClick={() => mutate(() => api.addFolder(mount), 'Scanning folder…')}><FolderPlus size={17} /> Add folder</button>
      <button className="primary" disabled={busy || !status?.folders.length} onClick={() => mutate(api.index, 'Indexing files…')}><RefreshCw size={16} /> Index files</button>
    </div>
    {busy && <p className="operation" role="status">{busy}</p>}
    {status && <div className="workspace-stats"><span><strong>{status.indexed}</strong> Indexed</span><span><strong>{status.discovered}</strong> Discovered</span><span><strong>{status.failed}</strong> Failed</span></div>}
    {!busy && (status?.pending > 0 || status?.running > 0) && <p className="operation">Select Index files to process files waiting to be indexed.</p>}
    <div className="folder-list">
      {status?.folders.map((folder) => <div className="folder-row" key={folder.path}><Folder size={19} /><div><strong>{folder.name}</strong><small title={folder.path}>{folder.path}</small></div><button className="subtle" disabled={busy} onClick={() => mutate(() => api.removeFolder(folder.path), 'Removing folder…')}>Remove</button></div>)}
      {status?.folders.length === 0 && <p className="plain-muted">Add a folder to make its documents searchable.</p>}
    </div>
    {status?.errors.length > 0 && <ul className="workspace-errors">{status.errors.slice(0, 8).map((error, index) => <li key={index}>{error}</li>)}</ul>}
    {!busy && status?.failed > 0 && <p className="operation">Check the affected files above, then select Index files to retry.</p>}
  </Modal>;
}

function Settings({ provider, managed, busy, onSave, onClose, error }) {
  const [model, setModel] = useState(provider?.model ?? 'qwen2.5:1.5b');
  const [port, setPort] = useState(provider?.port ?? 11434);
  return <Modal title="Model settings" onClose={onClose} error={error}>
    <form className="settings-form" onSubmit={(event) => { event.preventDefault(); onSave({ model: model.trim(), port: Number(port) }); }}>
      <label>Ollama model<input autoFocus required value={model} onChange={(event) => setModel(event.target.value)} /></label>
      <label>Loopback port<input required readOnly={managed} type="number" min="1" max="65535" value={port} onChange={(event) => setPort(event.target.value)} /></label>
      <p className="plain-muted">{managed ? 'Use a model installed in the Compose Ollama service.' : 'Start Ollama locally and pull this model before asking a question.'}</p>
      <div className="settings-actions"><button className="primary" disabled={busy || !model.trim()}>Save settings</button></div>
    </form>
  </Modal>;
}

function SearchScope({ folders, registered, onApply, onClose }) {
  const [selected, setSelected] = useState(() => folders.filter((path) => registered.some((entry) => entry.path === path)));
  function toggle(path) {
    setSelected((current) => current.includes(path) ? current.filter((item) => item !== path) : [...current, path]);
  }
  return <Modal title="Search scope" onClose={onClose}>
    <p className="plain-muted">Choose which folders this chat can search. Clear the selection to search all registered folders.</p>
    {folders.some((path) => !registered.some((entry) => entry.path === path)) && <p className="modal-alert" role="alert">A folder in this chat’s scope was removed. Apply a new scope to continue.</p>}
    <div className="folder-list">
      {registered.map(({ path, name }) => <label className="folder-row scope-folder" key={path}>
        <input type="checkbox" checked={selected.includes(path)} onChange={() => toggle(path)} aria-label={`${name} (${path})`} />
        <div><strong>{name}</strong><small title={path}>{path}</small></div>
      </label>)}
    </div>
    <div className="settings-actions scope-actions"><button type="button" className="secondary" disabled={!selected.length} onClick={() => setSelected([])}>Clear selection</button><button type="button" className="primary" onClick={() => onApply(selected)}>Apply scope</button></div>
  </Modal>;
}

function Message({ message, partial, onSource, activeSource, onRetry, canRetry, onSettings }) {
  if (message.role === 'user') return <article className="user-message"><div>{message.text}</div></article>;
  const sourceIsOpen = (source) => activeSource?.messageId === message.id && activeSource.id === source.id;
  const selectSource = (event, source) => onSource(event.currentTarget, { ...source, messageId: message.id });
  return <article className="assistant-message" aria-label="LocalAI answer">
    <Brand /><div className="assistant-body">
      {message.pending ? <>
        <div className="thinking" role="status"><span />{partial ? 'Showing answer…' : 'Looking through your files…'}</div>
        {partial && <p className="partial-answer" aria-hidden="true">{partial}</p>}
      </> : message.error ? <div className="message-error"><p>{message.error}</p><div className="message-actions">
        {message.action === 'model-settings' && <button className="secondary" onClick={onSettings}><Settings2 size={15} /> Open model settings</button>}
        {canRetry && <button className="secondary" onClick={onRetry}><RefreshCw size={15} /> Retry</button>}
      </div></div> : <>
        {message.text.split('\n').filter(Boolean).map((line, index) => <p key={index}>{line.split(/(\[\d+\])/g).map((piece, part) => {
          const source = message.sources?.find((item) => piece === `[${item.id}]`);
          return source ? <button key={part} className="citation" title={source.name} aria-label={`Source ${source.id}: ${source.name}`} aria-expanded={sourceIsOpen(source)} onClick={(event) => selectSource(event, source)}>{source.id}</button> : <React.Fragment key={part}>{piece}</React.Fragment>;
        })}</p>)}
        {!!message.sources?.length && <div className="sources">{message.sources.map((source) => <button key={source.id} aria-expanded={sourceIsOpen(source)} onClick={(event) => selectSource(event, source)} title={source.path}><FileText size={14} />{source.name}<span>{source.location}</span></button>)}</div>}
      </>}
    </div>
  </article>;
}

function App() {
  const [state, setState] = useState(null);
  const [threads, setThreads] = useState([]);
  const [activeId, setActiveId] = useState(null);
  const [collapsed, setCollapsed] = useState(false);
  const [modal, setModal] = useState(null);
  const [source, setSource] = useState(null);
  const [busy, setBusy] = useState('');
  const [asking, setAsking] = useState(false);
  const [partial, setPartial] = useState(null);
  const [error, setError] = useState('');
  const [prompt, setPrompt] = useState('');
  const [draftFolders, setDraftFolders] = useState([]);
  const input = useRef(null);
  const stopButton = useRef(null);
  const currentAnswer = useRef(null);
  const end = useRef(null);
  const sourceTrigger = useRef(null);
  const active = threads.find((thread) => thread.id === activeId);
  const messages = active?.messages ?? [];
  const selectedFiles = active?.selectedFiles ?? [];
  const previousFolder = messages.findLast((message) => message.role === 'user')?.folder;
  const folders = active ? (active.folders ?? (previousFolder ? [previousFolder] : [])) : draftFolders;
  const registered = state?.status.folders ?? [];
  const missingScope = folders.some((path) => !registered.some((entry) => entry.path === path));
  const scopeLabel = folders.length === 0 ? 'All folders' : folders.length === 1
    ? registered.find((entry) => entry.path === folders[0])?.name ?? 'Folder unavailable'
    : `${folders.length} folders`;
  const indexed = state?.status.indexed ?? 0;
  const canAsk = registered.length > 0;

  async function load() {
    setError('');
    try {
      const initial = await api.status();
      try { setThreads(JSON.parse(localStorage.getItem(`localai:chats:${initial.workspace}`) ?? '[]')); }
      catch { setThreads([]); }
      setState(initial);
    } catch (cause) { setError(cause.message); }
  }

  useEffect(() => { load(); }, []);
  useEffect(() => {
    if (!state?.workspace) return;
    try {
      const saved = threads.map((thread) => ({ ...thread, messages: thread.messages.map((message) =>
        message.pending ? { id: message.id, role: 'assistant', error: 'Response interrupted.' } : message,
      ) }));
      localStorage.setItem(`localai:chats:${state.workspace}`, JSON.stringify(saved));
    } catch { setError('This conversation could not be saved on this device.'); }
  }, [threads, state?.workspace]);
  const visibleProgress = partial?.threadId === activeId ? partial : null;
  useEffect(() => { end.current?.scrollIntoView({ block: 'end' }); }, [activeId, active?.messages, visibleProgress]);

  const focusComposer = () => requestAnimationFrame(() => input.current?.focus());
  const newChat = () => { setActiveId(null); setPrompt(''); setDraftFolders([]); setError(''); setSource(null); focusComposer(); };
  const select = (id) => { setActiveId(id); setPrompt(''); setError(''); setSource(null); };

  async function mutate(operation, label, close = false) {
    if (busy || asking) return;
    setError('');
    setBusy(label);
    try {
      const result = await operation();
      if (result) setState(result);
      if (close) setModal(null);
    } catch (cause) { setError(cause.message); }
    finally { setBusy(''); }
  }

  function updateMessage(threadId, messageId, update) {
    setThreads((current) => current.map((thread) => thread.id === threadId ? {
      ...thread, messages: thread.messages.map((message) => message.id === messageId ? { id: messageId, role: 'assistant', ...update } : message),
    } : thread));
  }

  async function revealAnswer(threadId, messageId, text, response) {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    // Animate the reviewed answer over at most 24 updates.
    const words = text.match(/\S+\s*/gu) ?? [];
    const step = Math.max(2, Math.ceil(words.length / 24));
    let revealed = '';
    for (let offset = 0; !response.stopped && offset + step < words.length; offset += step) {
      revealed += words.slice(offset, offset + step).join('');
      setPartial({ threadId, messageId, text: revealed.replace(/ ?\[\d+\]/g, '') });
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
  }

  async function ask(question, retry = false) {
    const value = question.trim();
    if (!value || currentAnswer.current || busy || !canAsk) return;
    if (missingScope) { openModal('scope'); return; }
    const threadId = active?.id ?? crypto.randomUUID();
    const messageId = crypto.randomUUID();
    const before = retry ? messages.slice(0, -2) : messages;
    const userMessage = retry ? messages.at(-2) : { id: crypto.randomUUID(), role: 'user', text: value };
    const context = chatContext(before, selectedFiles);
    const updated = {
      id: threadId, title: active?.title ?? value.slice(0, 76), folders, selectedFiles,
      messages: [...before, userMessage, { id: messageId, role: 'assistant', pending: true }],
    };
    const response = { stopped: false };
    currentAnswer.current = response;
    setThreads((current) => [updated, ...current.filter((thread) => thread.id !== threadId)]);
    setActiveId(threadId);
    setPrompt('');
    setError('');
    setAsking(true);
    focusComposer();
    try {
      const answer = await api.ask({ question: value, folders, context });
      if (answer.cancelled) response.stopped = true;
      if (!response.stopped && !answer.error) await revealAnswer(threadId, messageId, answer.text, response);
      updateMessage(threadId, messageId, response.stopped ? { error: 'Response stopped.' } : answer);
    } catch (cause) {
      updateMessage(threadId, messageId, { error: response.stopped ? 'Response stopped.' : cause.message });
    } finally {
      currentAnswer.current = null;
      setPartial(null);
      if (stopButton.current === document.activeElement) focusComposer();
      setAsking(false);
    }
  }

  function stop() {
    if (!currentAnswer.current || currentAnswer.current.stopped) return;
    currentAnswer.current.stopped = true;
    api.stop().catch((cause) => setError(cause.message));
  }

  const showSource = (trigger, item) => { sourceTrigger.current = trigger; setSource(item); };
  const closeSource = () => {
    setSource(null);
    requestAnimationFrame(() => sourceTrigger.current?.focus());
  };
  const openModal = (name) => { setError(''); setModal(name); };
  function toggleFile(path) {
    setThreads((current) => current.map((thread) => {
      if (thread.id !== activeId) return thread;
      const files = thread.selectedFiles ?? [];
      const next = files.includes(path) ? files.filter((file) => file !== path) : [...files, path].slice(0, MAX_FILES);
      return { ...thread, selectedFiles: next };
    }));
  }
  function applyScope(selected) {
    if (activeId) setThreads((current) => current.map((thread) => thread.id === activeId ? { ...thread, folders: selected } : thread));
    else setDraftFolders(selected);
    setModal(null);
    focusComposer();
  }
  const errorBanner = error && <div className="error-banner" role="alert"><AlertCircle size={17} /><span>{error}</span><IconButton icon={X} label="Dismiss error" onClick={() => setError('')} /></div>;
  return <div className={`app ${api.platform === 'darwin' ? 'darwin' : ''} ${collapsed ? 'collapsed' : ''} ${source ? 'with-source' : ''}`}>
    <Sidebar {...{ collapsed, threads, activeId, state }} onToggle={() => setCollapsed(true)} onNew={newChat} onSelect={select} onWorkspace={() => openModal('workspace')} onSettings={() => openModal('settings')} />
    <main className="main">
      <header className="topbar drag-area">
        <div className="topbar-start">
          {collapsed && <><IconButton icon={PanelLeftOpen} label="Show sidebar" onClick={() => setCollapsed(false)} /><IconButton icon={Plus} label="New chat" onClick={newChat} /></>}
          <button className="model-button" onClick={() => openModal('settings')}><span>LocalAI</span><ChevronDown size={14} /></button>
        </div>
        <button className="local-status" onClick={() => openModal('workspace')}><span className="status-dot" /> Local workspace</button>
      </header>
      {!modal && errorBanner}
      <div className={`chat-area ${messages.length ? 'has-messages' : 'empty-chat'}`}>
        {messages.length ? <div className="transcript" role="log" aria-label="Chat messages"><div className="chat-column">
          {messages.map((message, index) => <Message key={message.id} message={message} onSource={showSource} activeSource={source}
            partial={visibleProgress?.messageId === message.id ? visibleProgress.text : ''}
            canRetry={index === messages.length - 1 && messages[index - 1]?.role === 'user' && !asking && !busy && canAsk}
            onRetry={() => ask(messages[index - 1].text, true)} onSettings={() => openModal('settings')} />)}
          <div ref={end} />
        </div></div> : <section className="welcome"><Brand large /><h1>What are you looking for?</h1>
          <p>{indexed ? 'Search your own documents and get answers with sources.' : 'Add a folder and index your documents to start chatting.'}</p>
          {indexed ? <div className="prompt-hints">{prompts.map(({ label, text, icon: Icon }) => <button key={label} onClick={() => { setPrompt(text); focusComposer(); }}><Icon size={16} />{label}</button>)}</div> : <button className="secondary welcome-action" onClick={() => { if (!state) load(); else openModal('workspace'); }}><FolderPlus size={17} />{state ? 'Manage folders' : error ? 'Retry workspace' : 'Open workspace'}</button>}
        </section>}
        <div className="composer-wrap">
          <form className="composer" onSubmit={(event) => { event.preventDefault(); ask(prompt); }}>
            {!!selectedFiles.length && <div className="chat-files" role="group" aria-label="Selected files">
              {selectedFiles.map((file) => {
                const name = file.split(/[\\/]/).at(-1);
                return <button key={file} type="button" aria-label={`Remove ${name} from chat`} title={file} onClick={() => toggleFile(file)}>
                  <FileText size={14} /><span>{name}</span><X size={13} />
                </button>;
              })}
            </div>}
            <textarea ref={input} aria-label="Ask about your files" placeholder="Ask about your files…" rows={2} maxLength={1800} value={prompt} onChange={(event) => setPrompt(event.target.value)} onKeyDown={(event) => {
              if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) { event.preventDefault(); ask(prompt); }
            }} />
            <div className="composer-actions">
              <button type="button" className="attach" title="Manage folders" aria-label="Manage folders" onClick={() => openModal('workspace')}><Plus size={19} /></button>
              <button type="button" className="scope" aria-label={`Search scope: ${scopeLabel}`} aria-haspopup="dialog" disabled={!registered.length || asking} onClick={() => openModal('scope')}><Folder size={15} /><span>{scopeLabel}</span><ChevronDown size={14} /></button>
              {asking ? <button ref={stopButton} type="button" className="send" title="Stop response" aria-label="Stop response" onClick={stop}><Square size={14} fill="currentColor" /></button> : <button type="submit" className="send" title="Send question" aria-label="Send question" disabled={!prompt.trim() || !canAsk || !!busy}><ArrowUp size={21} /></button>}
            </div>
          </form>
          <p className="composer-note">{busy ? busy : state?.provider.model ? `Local model · ${state.provider.model}` : 'Opening workspace…'}</p>
        </div>
      </div>
    </main>
    {modal === 'workspace' && <Workspace state={state} error={error} busy={busy || (asking ? 'An answer is in progress.' : '')} onClose={() => setModal(null)} mutate={mutate} />}
    {modal === 'settings' && <Settings provider={state?.provider} managed={!!state?.mountedFolders} error={error} busy={busy || asking || !state} onClose={() => setModal(null)} onSave={(settings) => mutate(() => api.saveSettings(settings), 'Saving settings…', true)} />}
    {modal === 'scope' && <SearchScope folders={folders} registered={registered} onClose={() => setModal(null)} onApply={applyScope} />}
    {source && <SourcePreview key={`${source.messageId}:${source.id}`} source={source} onClose={closeSource} canDismiss={!modal}
      downloadOriginal={!!state?.mountedFolders} selected={selectedFiles.includes(source.path)} canSelect={selectedFiles.length < MAX_FILES} onToggleFile={() => toggleFile(source.path)} />}
  </div>;
}

createRoot(document.getElementById('root')).render(
  <FirstLaunch brand={<Brand />}><App /></FirstLaunch>,
);
