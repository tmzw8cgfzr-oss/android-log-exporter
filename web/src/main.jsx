import React, { useState, useEffect, useRef, useCallback } from 'react';
import { createRoot } from 'react-dom/client';
import { Button, Input, Select, Checkbox, Modal, Tag } from 'animal-island-ui';
import 'animal-island-ui/style';
import './app.css';

/* ═══════════ 后端 API ═══════════ */
async function apiGet(path) {
  const res = await fetch(path);
  return res.json();
}
async function apiPost(path, body) {
  const res = await fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return { status: res.status, data: await res.json() };
}

/* ═══════════ 运行日志 ═══════════ */
const LEVELS = {
  info:    { tag: 'INFO',    cls: 'info' },
  ok:      { tag: 'SUCCESS', cls: 'success' },
  success: { tag: 'SUCCESS', cls: 'success' },
  warn:    { tag: 'WARN',    cls: 'warn' },
  error:   { tag: 'ERROR',   cls: 'error' },
};

function App() {
  const [config, setConfig] = useState(null);
  const [adbOk, setAdbOk] = useState(false);
  const [devOk, setDevOk] = useState(false);
  const [logs, setLogs] = useState([]);          // 运行日志
  const [exporting, setExporting] = useState(false);
  const [lastExportDir, setLastExportDir] = useState('');
  const [checkStates, setCheckStates] = useState({});
  const [projModal, setProjModal] = useState(false);
  const [logDlg, setLogDlg] = useState(null);    // {mode, key}
  const [dlgName, setDlgName] = useState('');
  const [dlgPath, setDlgPath] = useState('');
  const [dlgRemark, setDlgRemark] = useState('');
  const [dlgEnabled, setDlgEnabled] = useState(false);
  const [dlgNote, setDlgNote] = useState('');
  const [inputDlg, setInputDlg] = useState(null); // {title,label,initial,resolve}
  const [confirmDlg, setConfirmDlg] = useState(null);
  const [menuKey, setMenuKey] = useState(null);  // 行菜单
  const autoScrollRef = useRef(true);
  const consoleRef = useRef(null);
  const saveTimer = useRef(null);
  const menuRef = useRef(null);
  const [menuPos, setMenuPos] = useState({ x: 0, y: 0 });

  const pushLog = useCallback((message, level = 'info') => {
    const lv = LEVELS[level] || LEVELS.info;
    setLogs(prev => [...prev, {
      ts: new Date().toTimeString().slice(0, 8),
      level: lv.tag, cls: lv.cls, message,
    }]);
  }, []);

  useEffect(() => {
    if (autoScrollRef.current && consoleRef.current) {
      consoleRef.current.scrollTop = consoleRef.current.scrollHeight;
    }
  }, [logs]);

  /* ═══════════ 配置持久化 ═══════════ */
  const saveConfig = useCallback((cfg, immediate = false) => {
    clearTimeout(saveTimer.current);
    const run = async () => {
      try {
        const { data } = await apiPost('/api/config', cfg);
        if (!data.ok) pushLog('配置自动保存失败: ' + (data.error || ''), 'error');
      } catch (e) {
        pushLog('配置自动保存失败: ' + e.message, 'error');
      }
    };
    immediate ? run() : (saveTimer.current = setTimeout(run, 400));
  }, [pushLog]);

  useEffect(() => {
    (async () => {
      const cfg = await apiGet('/api/config');
      setConfig(cfg);
      const st = await apiGet('/api/status');
      setAdbOk(st.adb_available);
      setDevOk(st.device_connected);
      if (!cfg.save_path && st.default_save_path) {
        cfg.save_path = st.default_save_path;
        setConfig({ ...cfg });
        saveConfig(cfg, true);
      }
      pushLog('就绪');
      // 测试钩子
      const dlg = new URLSearchParams(location.search).get('dialog');
      if (dlg === 'log') openLogDialog('add');
      if (dlg === 'proj') setProjModal(true);
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function updateConfig(mutator, immediate = false) {
    setConfig(prev => {
      const next = { ...prev };
      mutator(next);
      saveConfig(next, immediate);
      return next;
    });
  }

  const currentName = config?.current_project;
  const currentProject = config?.projects[currentName];
  const currentTypes = currentProject?.types || [];

  /* ═══════════ 项目管理 ═══════════ */
  function switchProject(name) {
    if (!config.projects[name] || name === currentName) return;
    updateConfig(c => { c.current_project = name; }, true);
    setCheckStates({});
    pushLog('已切换到项目: ' + name);
  }
  function uniqueProjectName(base) {
    let name = base, i = 2;
    while (config.projects[name]) name = `${base} ${i++}`;
    return name;
  }
  function inputModal(title, label, initial = '') {
    return new Promise(resolve => {
      setInputDlg({ title, label, initial, resolve });
    });
  }
  function confirmModal(title, text) {
    return new Promise(resolve => setConfirmDlg({ title, text, resolve }));
  }
  async function addProjectFlow() {
    const name = await inputModal('新增项目', '项目名称', uniqueProjectName('新项目'));
    if (!name) return;
    if (config.projects[name]) { pushLog(`项目「${name}」已存在`, 'warn'); return; }
    updateConfig(c => {
      c.projects[name] = { types: [] };
      c.current_project = name;
    }, true);
    setCheckStates({});
    renderProjModalRefresh();
    pushLog(`已新增项目: ${name}`, 'ok');
  }
  async function renameProjectFlow(old) {
    const name = await inputModal('重命名项目', '新的项目名称', old);
    if (!name || name === old) return;
    if (config.projects[name]) { pushLog(`项目「${name}」已存在`, 'warn'); return; }
    updateConfig(c => {
      c.projects[name] = c.projects[old];
      delete c.projects[old];
      if (c.current_project === old) c.current_project = name;
    }, true);
    renderProjModalRefresh();
    pushLog(`项目已重命名: ${old} → ${name}`, 'ok');
  }
  async function deleteProjectFlow(old) {
    if (Object.keys(config.projects).length <= 1) {
      pushLog('至少保留一个项目，无法删除', 'warn');
      return;
    }
    const yes = await confirmModal('删除项目', `确定删除项目「${old}」及其全部日志配置？此操作不可恢复。`);
    if (!yes) return;
    updateConfig(c => {
      delete c.projects[old];
      if (c.current_project === old) c.current_project = Object.keys(c.projects)[0];
    }, true);
    setCheckStates({});
    renderProjModalRefresh();
    pushLog(`已删除项目: ${old}`, 'warn');
  }
  const [projVersion, setProjVersion] = useState(0);
  function renderProjModalRefresh() { setProjVersion(v => v + 1); }

  /* ═══════════ 日志配置 ═══════════ */
  function toggleLog(key, checked) {
    updateConfig(c => {
      const t = c.projects[c.current_project].types.find(t => t.key === key);
      if (t) t.enabled = checked;
    });
  }
  async function deleteLog(key) {
    const lt = currentTypes.find(t => t.key === key);
    if (!lt) return;
    const yes = await confirmModal('删除日志', `确定删除日志「${lt.label}」？`);
    if (!yes) return;
    updateConfig(c => {
      const p = c.projects[c.current_project];
      p.types = p.types.filter(t => t.key !== key);
    }, true);
    pushLog(`已删除日志: ${lt.label}`, 'warn');
  }
  function openLogDialog(mode, key) {
    const lt = mode === 'edit' ? currentTypes.find(t => t.key === key) : null;
    setLogDlg({ mode, key });
    setDlgName(lt ? lt.label : '');
    setDlgPath(lt ? lt.device_path : '');
    setDlgRemark(lt ? lt.remark || '' : '');
    setDlgEnabled(lt ? !!lt.enabled : false);
    setDlgNote('');
  }
  function saveLogDialog() {
    const label = dlgName.trim();
    const path = dlgPath.trim();
    const remark = dlgRemark.trim();
    if (!label) { pushLog('请输入日志名称', 'warn'); return; }
    if (!path) { pushLog('请输入设备路径', 'warn'); return; }
    updateConfig(c => {
      const types = c.projects[c.current_project].types;
      if (logDlg.mode === 'edit') {
        const lt = types.find(t => t.key === logDlg.key);
        if (lt) Object.assign(lt, { label, device_path: path, remark, enabled: dlgEnabled });
      } else {
        types.push({ key: 'custom_' + Date.now(), label, device_path: path,
                     remark, enabled: dlgEnabled, pull_type: 'tar' });
      }
    }, true);
    setLogDlg(null);
    pushLog(`${logDlg.mode === 'edit' ? '已更新' : '已新增'}日志: ${label}`, 'ok');
  }
  async function dialogCheckPath() {
    const path = dlgPath.trim();
    if (!path) { setDlgNote('请先填写设备路径'); return; }
    setDlgNote('正在检测…');
    try {
      const { data } = await apiPost('/api/check_path', { path });
      setDlgNote(data.ok ? '✓ 路径存在' : '✗ ' + (data.error || data.detail || '路径不存在'));
    } catch (e) {
      setDlgNote('✗ 检测失败: ' + e.message);
    }
  }
  async function checkPath(key) {
    const lt = currentTypes.find(t => t.key === key);
    if (!lt) return;
    if (!lt.device_path) { pushLog(`${lt.label}: 未设置设备路径`, 'warn'); return; }
    setCheckStates(s => ({ ...s, [key]: 'checking' }));
    try {
      const { data } = await apiPost('/api/check_path', { path: lt.device_path });
      if (data.ok) {
        setCheckStates(s => ({ ...s, [key]: 'ok' }));
        pushLog(`${lt.label} 设备路径存在`, 'success');
      } else {
        const fail = !data.detail || /adb|设备/.test(data.error || '');
        setCheckStates(s => ({ ...s, [key]: fail ? 'fail' : 'missing' }));
        pushLog(`${lt.label} ${fail ? '检测失败' : '设备路径不存在'}：` +
                (data.error || data.detail || ''), fail ? 'error' : 'warn');
      }
    } catch (e) {
      setCheckStates(s => ({ ...s, [key]: 'fail' }));
      pushLog(`${lt.label} 检测失败: ${e.message}`, 'error');
    }
  }
  async function batchCheck() {
    const list = currentTypes.filter(t => t.device_path);
    if (!list.length) { pushLog('没有可检测的日志路径', 'warn'); return; }
    pushLog(`批量检测 ${list.length} 条路径…`);
    for (const lt of list) await checkPath(lt.key);
  }
  function copyText(text, what) {
    if (!text) { pushLog(`${what}为空，未复制`, 'warn'); return; }
    navigator.clipboard.writeText(text).then(
      () => pushLog(`${what}已复制到剪贴板`),
      () => pushLog('复制失败', 'error'));
  }

  /* ═══════════ 设备状态 & 导出 ═══════════ */
  async function refreshStatus() {
    try {
      const st = await apiGet('/api/status');
      setAdbOk(st.adb_available);
      setDevOk(st.device_connected);
      return st;
    } catch {
      setAdbOk(false); setDevOk(false);
      return { adb_available: false, device_connected: false };
    }
  }
  const selectedRows = currentTypes.filter(t => t.enabled && t.device_path.trim());
  const exportDisabledReason = () => {
    if (exporting) return '';
    if (!currentTypes.length) return '当前项目没有日志配置';
    if (!selectedRows.length) return '请先勾选要导出的日志';
    if (!(config?.save_path || '').trim()) return '请先设置保存位置';
    if (!adbOk) return 'ADB 不可用';
    if (!devOk) return '设备未连接';
    return '';
  };
  const exportReason = exportDisabledReason();

  async function manualExport() {
    if (exporting) return;
    if (exportReason) { pushLog('无法导出: ' + exportReason, 'warn'); return; }
    const rows = selectedRows.map(t => ({
      label: t.label, devicePath: t.device_path.trim(),
      pullType: t.pull_type || 'tar', key: t.key,
    }));
    setExporting(true);
    pushLog(`开始导出（${rows.length} 条日志）→ ${config.save_path}`);
    try {
      const { status, data } = await apiPost('/api/export', {
        save_path: config.save_path, logs: rows,
      });
      (data.events || []).forEach(ev => pushLog(ev.message, ev.level || 'info'));
      if (status !== 200 || data.error) throw new Error(data.error || '导出失败');
      setLastExportDir(data.export_dir || config.save_path);
      pushLog('导出完成', 'success');
    } catch (e) {
      pushLog('导出失败: ' + e.message, 'error');
    } finally {
      setExporting(false);
    }
  }
  async function openDir() {
    const dir = lastExportDir || (config?.save_path || '').trim();
    const { data } = await apiPost('/api/open_dir', { path: dir });
    if (!data.ok) pushLog('打开目录失败: ' + (data.error || ''), 'warn');
  }

  /* ═══════════ 行内菜单 ═══════════ */
  useEffect(() => {
    const close = e => { if (!menuRef.current?.contains(e.target)) setMenuKey(null); };
    document.addEventListener('click', close);
    return () => document.removeEventListener('click', close);
  }, []);

  const CHECK_BADGES = {
    idle:    { text: '未检测',    cls: 'idle' },
    checking:{ text: '检测中',    cls: 'checking' },
    ok:      { text: '路径正常',  cls: 'ok' },
    missing: { text: '路径不存在', cls: 'missing' },
    fail:    { text: '检测失败',  cls: 'fail' },
  };

  if (!config) return <div className="loading">加载中…</div>;

  const selectedCount = currentTypes.filter(t => t.enabled).length;
  const allChecked = currentTypes.length > 0 && selectedCount === currentTypes.length;
  const someChecked = selectedCount > 0 && selectedCount < currentTypes.length;

  return (
    <div className="layout">
      {/* 顶部工具栏 */}
      <header className="toolbar">
        <span className="app-mark" aria-hidden="true">
          <svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="3" fill="#2563eb"/><path d="M7 9.5l3 3-3 3M12.5 15.5H17" stroke="#fff" strokeWidth="1.8" fill="none" strokeLinecap="round" strokeLinejoin="round"/></svg>
        </span>
        <span className="app-title">路测日志导出工具</span>
        <span className="spacer" />
        <span className={'status-text ' + (adbOk ? 'ok' : 'bad')}>
          <span className="dot" />ADB {adbOk ? '可用' : '未找到'}
        </span>
        <span className={'status-text ' + (devOk ? 'ok' : 'bad')}>
          <span className="dot" />设备{devOk ? '已连接' : '未连接'}
        </span>
        <Button size="small" ghost onClick={async () => {
          await refreshStatus();
          pushLog('设备状态已刷新');
        }}>刷新</Button>
      </header>

      {/* 项目选择 */}
      <div className="project-bar">
        <span className="lbl">当前项目</span>
        <Select
          style={{ width: 200 }}
          options={Object.keys(config.projects).map(n => ({ key: n, label: n }))}
          value={currentName}
          onChange={switchProject}
          aria-label="切换项目"
        />
        <Button size="small" onClick={() => setProjModal(true)}>管理</Button>
      </div>

      {/* 日志列表 */}
      <section className="list-panel">
        <div className="list-head">
          <h2>日志列表</h2>
          <span className="spacer" />
          <button type="button" className="link-btn" onClick={() => openLogDialog('add')}>＋ 新增日志</button>
        </div>
        <div className="table">
          <div className="thead">
            <input type="checkbox" checked={allChecked} ref={el => {
              if (el) el.indeterminate = someChecked;
            }} onChange={e => {
              const v = e.target.checked;
              updateConfig(c => {
                c.projects[c.current_project].types.forEach(t => { t.enabled = v; });
              });
            }} title="全选 / 取消全选" />
            <span>日志名称与设备路径</span>
            <span className="spacer" />
            <span className="col-state">路径状态</span>
            <span className="col-more" />
          </div>
          <div className="rows">
            {currentTypes.map((lt, idx) => {
              const badge = CHECK_BADGES[checkStates[lt.key] || 'idle'];
              return (
                <div key={lt.key} className={'log-row' + (lt.enabled ? ' selected' : '')}>
                  <input type="checkbox" checked={!!lt.enabled}
                         onChange={e => toggleLog(lt.key, e.target.checked)} />
                  <div className="log-main">
                    <div className="log-name">{lt.label}</div>
                    <div className={'log-path' + (lt.device_path ? '' : ' missing')}
                         title={lt.device_path + (lt.remark ? '\n备注: ' + lt.remark : '')}
                         onClick={() => copyText(lt.device_path, '路径')}>
                      {lt.device_path || '（未设置设备路径）'}
                    </div>
                  </div>
                  <div className="col-state">
                    <span className={'state-badge ' + badge.cls}>
                      <span className="dot" />{badge.text}
                    </span>
                  </div>
                  <div className="col-more" style={{ position: 'relative' }}>
                    <button type="button" className="more-btn"
                            onClick={e => {
                              e.stopPropagation();
                              const r = e.currentTarget.getBoundingClientRect();
                              setMenuPos({ x: r.right - 140, y: r.bottom + 4 });
                              setMenuKey(menuKey === lt.key ? null : lt.key);
                            }}>⋯</button>
                    {menuKey === lt.key && (
                      <div className="menu" ref={menuRef}
                           style={{ left: menuPos.x, top: menuPos.y }}>
                        <button onClick={() => { setMenuKey(null); openLogDialog('edit', lt.key); }}>编辑</button>
                        <button onClick={() => { setMenuKey(null); checkPath(lt.key); }}>检测路径</button>
                        <button onClick={() => { setMenuKey(null); copyText(lt.device_path, '路径'); }}>复制路径</button>
                        <div className="sep" />
                        <button className="danger" onClick={() => { setMenuKey(null); deleteLog(lt.key); }}>删除</button>
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
            {!currentTypes.length && (
              <div className="empty-hint">暂无日志配置，点击右上角「＋ 新增日志」添加</div>
            )}
          </div>
        </div>
        <div className="tfoot">
          <span>已选择 <b>{selectedCount} / {currentTypes.length}</b> 项日志</span>
          <span className="spacer" />
          <button type="button" className="link-btn" onClick={batchCheck}>批量检测</button>
        </div>
      </section>

      {/* 导出操作栏 */}
      <div className="export-bar">
        <span className="lbl">保存位置</span>
        <Input style={{ flex: 1, fontFamily: 'var(--mono)', fontSize: 12.5 }}
               value={config.save_path || ''}
               onChange={e => updateConfig(c => { c.save_path = e.target.value; })} />
        <Button onClick={() => inputModal('保存位置', '本地保存目录（绝对路径）', config.save_path || '')
          .then(v => { if (v) updateConfig(c => { c.save_path = v; }, true); })}>浏览…</Button>
        {lastExportDir && <Button onClick={openDir}>打开目录</Button>}
        <Button type="primary" loading={exporting}
                disabled={!!exportReason && !exporting}
                title={exportReason || '立即导出选中的日志'}
                onClick={manualExport}>
          {exporting ? '正在导出…' : `立即导出 (${selectedRows.length})`}
        </Button>
      </div>

      {/* 运行日志 */}
      <section className="console-panel">
        <div className="console-head">
          <h2>运行日志</h2>
          <span className="meta">{logs.length} 条</span>
          <span className="spacer" />
          <button type="button" className="link-btn" onClick={() => {
            copyText(logs.map(l => `[${l.ts}] [${l.level}] ${l.message}`).join('\n'), '日志');
          }}>复制</button>
          <button type="button" className="link-btn" onClick={() => setLogs([])}>清空</button>
        </div>
        <div className="console-scroll" ref={el => {
          consoleRef.current = el;
        }} onScroll={e => {
          const el = e.currentTarget;
          autoScrollRef.current = el.scrollTop + el.clientHeight >= el.scrollHeight - 6;
        }}>
          {logs.map((l, i) => (
            <div className="console-line" key={i}>
              <span className="console-time">{l.ts}</span>
              <span className={'console-level ' + l.cls}>{l.level}</span>
              <span className="console-msg">{l.message}</span>
            </div>
          ))}
        </div>
      </section>

      {/* 日志编辑弹窗 */}
      <Modal open={!!logDlg} title={logDlg?.mode === 'edit' ? '编辑日志' : '新增日志'}
             width={440}
             footer={<>
               <Button onClick={dialogCheckPath}>检测路径</Button>
               <span style={{ flex: 1 }} />
               <Button onClick={() => setLogDlg(null)}>取消</Button>
               <Button type="primary" onClick={saveLogDialog}>保存</Button>
             </>}
             onClose={() => setLogDlg(null)}>
        <label className="fld">日志名称</label>
        <Input value={dlgName} onChange={e => setDlgName(e.target.value)} />
        <label className="fld">设备日志路径</label>
        <Input value={dlgPath} onChange={e => setDlgPath(e.target.value)} />
        <label className="fld">备注（选填）</label>
        <Input value={dlgRemark} onChange={e => setDlgRemark(e.target.value)} />
        <div className="check-row">
          <input type="checkbox" id="dlgEnabled" checked={dlgEnabled}
                 onChange={e => setDlgEnabled(e.target.checked)} />
          <label htmlFor="dlgEnabled">默认勾选（导出时自动选中）</label>
        </div>
        <div className="modal-note">{dlgNote}</div>
      </Modal>

      {/* 项目管理弹窗 */}
      <Modal open={projModal} title="项目管理" width={460}
             footer={<Button type="primary" onClick={addProjectFlow}>新增项目</Button>}
             onClose={() => setProjModal(false)}
             key={projVersion}>
        <div className="proj-list">
          {Object.keys(config.projects).map(name => (
            <div className="proj-item" key={name}>
              <span className="name" title={name}>
                {name}
                {name === currentName && <span className="cur">当前</span>}
              </span>
              <span className="cnt">{config.projects[name].types.length} 条</span>
              {name !== currentName && (
                <Button size="small" ghost onClick={() => { switchProject(name); renderProjModalRefresh(); }}>切换</Button>
              )}
              <Button size="small" ghost onClick={() => renameProjectFlow(name)}>重命名</Button>
              <Button size="small" ghost danger onClick={() => deleteProjectFlow(name)}>删除</Button>
            </div>
          ))}
        </div>
      </Modal>

      {/* 输入弹窗 */}
      <Modal open={!!inputDlg} title={inputDlg?.title || ''} width={380}
             footer={<>
               <Button onClick={() => { inputDlg?.resolve(null); setInputDlg(null); }}>取消</Button>
               <Button type="primary" onClick={() => {
                 const v = document.getElementById('globalInputField').value.trim();
                 inputDlg?.resolve(v); setInputDlg(null);
               }}>确定</Button>
             </>}
             onClose={() => { inputDlg?.resolve(null); setInputDlg(null); }}>
        <label className="fld">{inputDlg?.label}</label>
        <Input id="globalInputField" defaultValue={inputDlg?.initial || ''} />
      </Modal>

      {/* 确认弹窗 */}
      <Modal open={!!confirmDlg} title={confirmDlg?.title || ''} width={380}
             footer={<>
               <Button onClick={() => { confirmDlg?.resolve(false); setConfirmDlg(null); }}>取消</Button>
               <Button danger onClick={() => { confirmDlg?.resolve(true); setConfirmDlg(null); }}>删除</Button>
             </>}
             onClose={() => { confirmDlg?.resolve(false); setConfirmDlg(null); }}>
        <p className="confirm-text">{confirmDlg?.text}</p>
      </Modal>
    </div>
  );
}

createRoot(document.getElementById('root')).render(<App />);
