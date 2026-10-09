import { useCallback, useEffect, useRef, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { Alert, Button, Card, Checkbox, Collapse, Flex, Form, Input, InputNumber, List, Modal, Progress, Select, Space, Spin, Steps, Table, Tabs, Tag, Typography, message } from 'antd';
import { BookOutlined, CheckCircleOutlined, CommentOutlined, LoginOutlined, PauseOutlined, PlayCircleOutlined, ReloadOutlined, SearchOutlined, SettingOutlined } from '@ant-design/icons';
import { fanqieApi, type Book, type Plan, type PlanChapter, type QueueItem, type ReleaseEntry, type Source, type Workbench, type WorkbenchConfig } from '../services/fanqieApi';
import './FanqieWorkbench.css';

const { Title, Paragraph, Text } = Typography;
const phaseNames: Record<string, string> = { pending: '等待创作', generating: '创作中', ready: '待提交', submitting: '提交并核对中', submitted: '已提交', uncertain: '需要核对', failed: '创作失败' };
const runNames: Record<string, string> = { idle: '未开始', running: '自动运行中', paused: '已暂停', completed: '本轮完成' };
const releaseNames: Record<string, string> = { ready: '待提交', preparing: '准备正文', submission_started: '正在提交', accepted_pending_readback: '已接收，待完整核对', verified: '正文已核对', uncertain: '需要核对', rejected: '平台拒绝' };

export default function FanqieWorkbench() {
  const { projectId = '' } = useParams();
  const [data, setData] = useState<Workbench | null>(null);
  const [loadError, setLoadError] = useState(false);
  const [busy, setBusy] = useState('');
  const [tab, setTab] = useState('setup');
  const [books, setBooks] = useState<Book[]>([]);
  const [chat, setChat] = useState('');
  const [guidance, setGuidance] = useState('');
  const [mode, setMode] = useState<'generate' | 'submit'>('generate');
  const [authorized, setAuthorized] = useState(false);
  const [planning, setPlanning] = useState('');
  const [sourceOpen, setSourceOpen] = useState(false);
  const [editing, setEditing] = useState<PlanChapter | null>(null);
  const [planDraft, setPlanDraft] = useState<{ plan: Plan; revision: number } | null>(null);
  const [preview, setPreview] = useState<{ title: string; content: string } | null>(null);
  const [configForm] = Form.useForm<WorkbenchConfig>();
  const [sourceForm] = Form.useForm();
  const [chapterForm] = Form.useForm<PlanChapter>();
  const [releaseForm] = Form.useForm();
  const initialized = useRef('');
  const requestSequence = useRef(0);

  const refresh = useCallback(async () => {
    const seq = ++requestSequence.current;
    const value = await fanqieApi.get(projectId);
    if (seq === requestSequence.current) {
      setData(value);
      setLoadError(false);
      if (initialized.current !== projectId) {
        configForm.setFieldsValue(value.state.config);
        setMode(value.mode === 'submit' ? 'submit' : 'generate');
        if (value.state.release) setTab('release');
        initialized.current = projectId;
      }
    }
    return value;
  }, [projectId, configForm]);

  useEffect(() => {
    const sequence = requestSequence;
    setData(null);
    void refresh().catch(() => setLoadError(true));
    return () => { sequence.current++; };
  }, [refresh]);

  const active = data?.run_status === 'running' || data?.queue.some(i => ['generating', 'submitting'].includes(i.status));
  useEffect(() => {
    if (!active) return;
    const timer = window.setInterval(() => { void refresh().catch(() => setLoadError(true)); }, 3000);
    return () => window.clearInterval(timer);
  }, [active, refresh]);

  async function act(name: string, action: () => Promise<unknown>) {
    setBusy(name);
    try { await action(); await refresh(); }
    catch { /* Shared API interceptor displays a bounded server error. */ }
    finally { setBusy(''); }
  }

  if (!data) return <Card>{loadError ? <Alert type="error" message="工作台加载失败" action={<Button onClick={() => void refresh()}>重试</Button>} /> : <Spin tip="加载番茄工作台…"><div style={{ height: 200 }} /></Spin>}</Card>;

  const { state, queue } = data;
  const frozen = queue.length > 0;
  const disabled = Boolean(busy) || Boolean(active);
  const written = queue.filter(i => i.words > 0).length;
  const submitted = queue.filter(i => i.status === 'submitted').length;
  const confirmed = Boolean(state.confirmed_hash);
  const selectedSources = state.sources.filter(s => s.selected);
  const total = queue.length || state.config.chapter_count;

  async function generatePlan() {
    let revision = data!.revision;
    try {
      while (true) {
        const result = await fanqieApi.post<{ revision: number; planned: number; total: number }>(projectId, 'outline/draft', { revision });
        revision = result.revision;
        setPlanning(`细纲已保存 ${result.planned} / ${result.total} 章`);
        await refresh();
        if (result.planned >= result.total) break;
      }
    } finally { setPlanning(''); }
  }

  async function reconcile(item: QueueItem, confirmedAbsent = false, acceptedRemoteId = '') {
    const result = await fanqieApi.post<{ resolved: boolean; message?: string; matches?: { remote_id: string; remote_status: string }[] }>(projectId, `queue/${item.id}/reconcile`, { confirmed_absent: confirmedAbsent, accepted_remote_id: acceptedRemoteId });
    if (result.resolved) { message.success('章节记录已核对'); return; }
    Modal.confirm({
      title: '核对番茄端记录',
      content: <Space direction="vertical"><Text>{result.message}</Text><a href={`https://fanqienovel.com/main/writer/chapter-manage/${state.config.book_id}`} target="_blank" rel="noreferrer">打开番茄章节管理</a>{result.matches?.map(m => <Text key={m.remote_id}>候选章节 ID：{m.remote_id} · {m.remote_status}</Text>)}</Space>,
      okText: result.matches?.length === 1 ? '我已核对正文，绑定此记录' : '我已核对，平台没有此章',
      cancelText: '暂不处理',
      okButtonProps: { disabled: (result.matches?.length || 0) > 1 || Boolean(item.remote_id) },
      onOk: () => act('reconcile', () => reconcile(item, !result.matches?.length, result.matches?.[0]?.remote_id || '')),
    });
  }

  const setup = <Space direction="vertical" size="large" style={{ width: '100%' }}>
    <Alert type="info" showIcon message="一次配置，确认大纲后连续创作" description="先配置模型，登录番茄并选择已创建的作品。浏览器登录失效、平台限制或提交结果不明确时，任务会暂停并提示你处理。" />
    <Flex gap={16} wrap>
      <Card title={<><SettingOutlined /> 创作模型</>} style={{ flex: '1 1 280px' }}><Paragraph>使用 MuMu 的自定义 API 地址、Key 和模型名。素材筛选、大纲讨论与正文创作都会使用你的模型设置。</Paragraph><Link to="/settings"><Button>打开模型设置</Button></Link></Card>
      <Card title={<><LoginOutlined /> 番茄账号 <Tag color={data.connected ? 'green' : 'default'}>{data.connected ? '已保存登录会话' : '尚未连接'}</Tag></>} style={{ flex: '1 1 360px' }}>
        <Paragraph>在本机独立浏览器中手动登录。若还没有作品，请先在番茄作家平台创建作品。</Paragraph>
        <Space wrap><Button disabled={disabled} onClick={() => act('login', () => fanqieApi.login())}>打开登录窗口</Button><Button disabled={disabled} onClick={() => act('finish', async () => { const r = await fanqieApi.finish(); setBooks(r.books); message.success('登录已保存，请选择作品'); })}>我已完成登录</Button><Button disabled={disabled || !data.connected} onClick={() => act('books', async () => { setBooks((await fanqieApi.books()).books); })}>读取我的作品</Button></Space>
      </Card>
    </Flex>
    <Card title="选题与写作计划">
      <Form form={configForm} layout="vertical" onFinish={values => act('config', () => fanqieApi.put(projectId, 'config', { ...state.config, ...values, book_name: books.find(b => b.book_id === values.book_id)?.book_name || state.config.book_name, revision: data.revision }))}>
        <Form.Item name="topic" label="你想写的故事" rules={[{ required: true, whitespace: true, message: '请填写选题' }]}><Input.TextArea rows={3} maxLength={3000} disabled={frozen} placeholder="例如：晚明小县城里的验尸学徒，凭观察和推理卷入一场盐税案。慢热、重人物，不要系统外挂。" /></Form.Item>
        <Flex gap={24} wrap>
          <Form.Item name="chapter_count" label="全书章节数"><InputNumber min={1} max={2000} disabled={frozen} /></Form.Item>
          <Form.Item name="target_words" label="每章目标字数"><InputNumber min={1000} max={8000} step={500} disabled={frozen} /></Form.Item>
          <Form.Item name="interval_seconds" label="提交间隔（秒）"><InputNumber min={5} max={3600} /></Form.Item>
        </Flex>
        <Form.Item name="book_id" label="目标番茄作品（自动提交前必选）"><Select allowClear disabled={queue.some(i => ['submitting', 'submitted', 'uncertain'].includes(i.status))} placeholder="登录后点击“读取我的作品”" options={(books.length ? books : state.config.book_id ? [{ book_id: state.config.book_id, book_name: state.config.book_name }] : []).map(b => ({ label: `${b.book_name} · ${b.book_id}`, value: b.book_id }))} onClear={() => configForm.setFieldValue('book_id', '')} /></Form.Item>
        <Collapse items={[{ key: 'reader', label: '素材与评论接口', children: <><Paragraph type="secondary">默认接口来自 mcp-server-fanqie 所使用的第三方公开阅读服务，可自行替换。它只接收检索词和书籍 ID；服务不可用时可以手动添加资料。</Paragraph><Form.Item name="reader_api_base" label="阅读服务地址" rules={[{ required: true }]}><Input /></Form.Item></> }]} />
        <Button type="primary" htmlType="submit" loading={busy === 'config'} disabled={disabled} style={{ marginTop: 16 }}>保存配置</Button>
      </Form>
    </Card>
  </Space>;

  const sources = <Space direction="vertical" size="middle" style={{ width: '100%' }}>
    <Paragraph>AI 根据选题检索同类书籍的简介、题材和背景知识，再选择有用资料。可补充自己的文本、笔记或合法取得的小说片段。</Paragraph>
    <Space wrap><Button type="primary" icon={<SearchOutlined />} loading={busy === 'research'} disabled={disabled || frozen} onClick={() => act('research', () => fanqieApi.post(projectId, 'research', { revision: data.revision }))}>检索并自动筛选</Button><Button disabled={disabled || frozen} onClick={() => setSourceOpen(true)}>添加我的资料</Button><Text type="secondary">已选 {selectedSources.length} / {state.sources.length} 项</Text></Space>
    {state.research_warnings.map((w, i) => <Alert key={i} type="warning" message={w} />)}
    <Table<Source> rowKey="id" dataSource={state.sources} pagination={{ pageSize: 6 }} scroll={{ x: 650 }} rowSelection={{ selectedRowKeys: selectedSources.map(s => s.id), getCheckboxProps: () => ({ disabled: disabled || frozen }), onChange: keys => act('select', () => fanqieApi.put(projectId, 'sources/selection', { revision: data.revision, source_ids: keys })) }} columns={[
      { title: '资料', dataIndex: 'title', render: (title: string, s) => <Space direction="vertical"><Text strong>{title}</Text>{s.url && <a href={s.url} target="_blank" rel="noreferrer">查看来源</a>}<Text type="secondary">{new Date(s.retrieved_at).toLocaleDateString()} · {s.kind === 'comparable' ? '同类作品' : s.kind === 'manual' ? '自备素材' : '背景知识'}</Text></Space> },
      { title: '采用理由', dataIndex: 'reason', render: (value: string) => value || '可手动勾选' },
      { title: '内容', render: (_, s) => <Button type="link" onClick={() => setPreview({ title: s.title, content: s.text })}>阅读摘要</Button> },
    ]} />
  </Space>;

  const outline = <Space direction="vertical" size="large" style={{ width: '100%' }}>
    <Card title="与 AI 讨论大纲" extra={confirmed ? <Tag color="green">已确认</Tag> : <Tag>讨论中</Tag>}>
      <div style={{ maxHeight: 400, overflowY: 'auto', marginBottom: 16 }}>
        {!state.messages.length && <Paragraph type="secondary">告诉 AI 你的主角、风格、情节偏好或结局要求。讨论满意后生成逐章细纲，最后由你确认。</Paragraph>}
        {state.messages.map((m, i) => <Card key={i} size="small" style={{ marginBottom: 10, background: m.role === 'user' ? 'var(--color-bg-layout, #f6f8fa)' : undefined }}><Text strong>{m.role === 'user' ? '你' : '创作助手'}</Text><Paragraph style={{ whiteSpace: 'pre-wrap', marginTop: 6, marginBottom: 0 }}>{m.content}</Paragraph></Card>)}
      </div>
      <Input.TextArea aria-label="大纲讨论意见" value={chat} onChange={e => setChat(e.target.value)} rows={3} maxLength={8000} disabled={frozen} placeholder="例如：保留悬疑线，但让主角与师父的冲突贯穿全书，结局不要突然反转。" />
      <Space wrap style={{ marginTop: 12 }}><Button loading={busy === 'discuss'} disabled={disabled || frozen || !chat.trim()} onClick={() => act('discuss', async () => { await fanqieApi.post(projectId, 'discuss', { revision: data.revision, message: chat }); setChat(''); })}>发送讨论意见</Button><Button type="primary" loading={busy === 'outline'} disabled={disabled || frozen} onClick={() => act('outline', generatePlan)}>{state.outline ? state.outline.chapters.length < state.config.chapter_count ? '继续生成剩余细纲' : '按讨论重新生成细纲' : '生成逐章细纲'}</Button><Text>{planning}</Text></Space>
    </Card>
    {state.outline && <Card title={`全书大纲 · ${state.outline.chapters.length} 章`} extra={<Space><Button disabled={disabled || frozen} onClick={() => setPlanDraft({ plan: structuredClone(state.outline!), revision: data.revision })}>编辑总纲与结局</Button><Button type="primary" icon={<CheckCircleOutlined />} disabled={disabled || frozen || state.outline.chapters.length !== state.config.chapter_count} onClick={() => act('confirm', () => fanqieApi.post(projectId, 'outline/confirm', { revision: data.revision }))}>确认当前大纲</Button></Space>}>
      <Paragraph style={{ whiteSpace: 'pre-wrap' }}>{state.outline.premise}</Paragraph><Collapse items={[{ key: 'ending', label: '计划结局', children: <Paragraph style={{ whiteSpace: 'pre-wrap' }}>{state.outline.ending}</Paragraph> }]} />
      <Table<PlanChapter> rowKey="number" style={{ marginTop: 16 }} dataSource={state.outline.chapters} pagination={{ pageSize: 10 }} columns={[
        { title: '章', dataIndex: 'number', width: 65 }, { title: '标题', dataIndex: 'title', width: 180 }, { title: '情节安排', dataIndex: 'synopsis' },
        { title: '', width: 70, render: (_, c) => <Button type="link" disabled={disabled || frozen} onClick={() => { setEditing(c); chapterForm.setFieldsValue(c); setPlanDraft({ plan: structuredClone(state.outline!), revision: data.revision }); }}>编辑</Button> },
      ]} scroll={{ x: 650 }} />
      {frozen && <Text type="secondary">本书已按此大纲启动。后续步骤会使用这一版，避免生成途中发生设定漂移。</Text>}
    </Card>}
  </Space>;

  const writing = <Space direction="vertical" size="large" style={{ width: '100%' }}>
    <Card title={<><PlayCircleOutlined /> 自动创作 <Tag color={active ? 'processing' : 'default'}>{runNames[data.run_status] || data.run_status}</Tag></>}>
      <Flex gap={24} wrap><div style={{ flex: '1 1 250px' }}><Text>正文已完成 {written} / {total} 章</Text><Progress percent={Math.round(written / total * 100)} /></div><div style={{ flex: '1 1 250px' }}><Text>番茄已确认提交 {submitted} / {total} 章</Text><Progress percent={Math.round(submitted / total * 100)} strokeColor="#e76d54" /></div></Flex>
      <Space direction="vertical" style={{ width: '100%' }} size="middle">
        <Select aria-label="自动创作模式" value={mode} style={{ width: 300, maxWidth: '100%' }} disabled={Boolean(active)} onChange={v => { setMode(v); setAuthorized(false); }} options={[{ value: 'generate', label: '连续创作，保存到本地章节管理' }, { value: 'submit', label: '连续创作，并自动提交番茄' }]} />
        {mode === 'submit' && <Alert type="info" message={`提交目标：${state.config.book_name || '尚未选择作品'} ${state.config.book_id ? `（${state.config.book_id}）` : ''}`} description={<Checkbox checked={authorized} disabled={Boolean(active)} onChange={e => setAuthorized(e.target.checked)}>我允许按已确认大纲，向这个作品连续提交后续章节，并声明使用了 AI 创作。</Checkbox>} />}
        <Space wrap><Button type="primary" icon={<PlayCircleOutlined />} disabled={Boolean(state.release) || disabled || !confirmed || (mode === 'submit' && (!authorized || !data.connected || !state.config.book_id))} loading={busy === 'run'} onClick={() => act('run', () => fanqieApi.post(projectId, 'run', { revision: data.revision, mode, authorize_submission: authorized }))}>{frozen ? '继续任务' : '开始自动创作'}</Button><Button icon={<PauseOutlined />} disabled={!active || Boolean(busy)} onClick={() => act('pause', () => fanqieApi.post(projectId, 'pause'))}>完成当前步骤后暂停</Button><Link to={`/project/${projectId}/chapters`}>查看章节管理</Link></Space>
        <Text type="secondary">任务由后端持续运行，可以关闭这个页面；请保持后端和电脑运行。已提交表示平台收到章节，审核与公开状态以番茄为准。生成后的提交正文使用固定快照。</Text>
        {!confirmed && <Alert type="warning" message="请先在“大纲与讨论”中确认完整大纲。" />}
      </Space>
    </Card>
    {data.error && <Alert type="error" showIcon message={data.error} />}
    <Table<QueueItem> rowKey="id" dataSource={queue} pagination={{ pageSize: 15 }} scroll={{ x: 760 }} columns={[
      { title: '章', dataIndex: 'chapter_number', width: 60 }, { title: '标题', dataIndex: 'title' }, { title: '字数', dataIndex: 'words', width: 80 },
      { title: '进度', render: (_, i) => <Space direction="vertical" size={0}><Tag color={i.status === 'submitted' ? 'green' : i.status === 'uncertain' || i.status === 'failed' ? 'red' : 'blue'}>{phaseNames[i.status] || i.status}</Tag>{i.remote_status && <Text type="secondary">{i.remote_status}</Text>}{i.error && <Text type="danger">{i.error}</Text>}</Space> },
      { title: '操作', width: 160, render: (_, i) => <Space><Button type="link" disabled={!i.words} onClick={() => act('preview', async () => setPreview(await fanqieApi.preview(projectId, i.id)))}>预览</Button>{['uncertain', 'submitted'].includes(i.status) && <Button type="link" disabled={disabled} onClick={() => act('reconcile', () => reconcile(i))}>核对</Button>}</Space> },
    ]} />
  </Space>;

  const release = <Space direction="vertical" size="large" style={{ width: '100%' }}>
    <Card title="精修稿与定时发布" extra={<Tag color={active ? 'processing' : 'default'}>{runNames[data.run_status] || data.run_status}</Tag>}>
      <Paragraph>使用章节管理中已经完成的正文，替换现有章节，并把后续章节交给番茄平台定时发布。北京时间及每日章节数以已核对的排期为准；审核可能影响实际公开时间。</Paragraph>
      {!state.release ? <Form form={releaseForm} layout="vertical" initialValues={{ replace_count: 2, draft_id: '' }} onFinish={values => act('release-prepare', () => fanqieApi.post(projectId, 'release/prepare', { ...values, revision: data.revision }))}>
        <Text>目标作品：{state.config.book_name || '请先在连接与选题中绑定作品'}</Text>
        <Flex gap={24} wrap style={{ marginTop: 16 }}>
          <Form.Item name="first_day" label="后续章节首个发布日期（北京时间）" rules={[{ required: true }]}><Input type="date" /></Form.Item>
          <Form.Item name="replace_count" label="替换已发布的前几章"><InputNumber min={0} max={state.config.chapter_count - 1} /></Form.Item>
          <Form.Item name="draft_id" label="复用的下一章草稿 ID（如有）"><Input placeholder="番茄现有草稿 ID" /></Form.Item>
        </Flex>
        <Button htmlType="submit" type="primary" disabled={disabled || !state.config.book_id} loading={busy === 'release-prepare'}>读取番茄并准备排期</Button>
      </Form> : <Space direction="vertical" size="middle" style={{ width: '100%' }}>
        <Text strong>{state.release.book_name} · {state.release.chapters.length} 章 · 替换前 {state.release.replace_count} 章</Text>
        {state.release.volumes && <Space wrap>{state.release.volumes.map(v => <Tag key={v.name}>{v.name}（{v.first}—{v.last}章）{v.volume_id ? '' : ' · 上传到本卷时创建'}</Tag>)}</Space>}
        <Text>平台已接收 {state.release.chapters.filter(e => ['accepted_pending_readback', 'verified'].includes(e.state)).length} 章；定时已核对 {state.release.chapters.filter(e => e.schedule_verified).length} 章；正文回读一致 {state.release.chapters.filter(e => e.body_verified).length} 章。</Text>
        <Space wrap>
          <Button type="primary" disabled={disabled || data.run_status === 'completed'} loading={busy === 'release-start'} onClick={() => act('release-start', () => fanqieApi.post(projectId, 'release/start', { revision: data.revision, authorize_submission: true }))}>提交精修稿并按排期定时</Button>
          <Button disabled={!active || Boolean(busy)} onClick={() => act('pause', () => fanqieApi.post(projectId, 'pause'))}>当前步骤后暂停</Button>
          <Button disabled={disabled} loading={busy === 'release-check'} onClick={() => act('release-check', () => fanqieApi.post(projectId, 'release/reconcile'))}>核对番茄状态</Button>
          <Button disabled={disabled || data.run_status !== 'paused'} loading={busy === 'release-refresh'} onClick={() => act('release-refresh', () => fanqieApi.post(projectId, 'release/refresh-manuscript', { revision: data.revision }))}>同步章节修改并保留排期</Button>
          <Link to={`/project/${projectId}/chapters`}>查看精修正文</Link>
        </Space>
        <Text type="secondary">提交过程由工作台后端执行，可关闭此页面。所有定时核对成功后，番茄会按排期处理，无需每天保持电脑开机。结果不明确时保留回执并暂停。</Text>
      </Space>}
    </Card>
    {data.error && <Alert type="error" showIcon message={data.error} />}
    {state.release && <Table<ReleaseEntry> rowKey="number" dataSource={state.release.chapters} pagination={{ pageSize: 15 }} scroll={{ x: 850 }} columns={[
      { title: '章', dataIndex: 'number', width: 60 }, { title: '标题', dataIndex: 'title' },
      { title: '分卷', render: (_, e) => <Space direction="vertical" size={0}><Text>{e.volume_name || '待设置'}</Text>{e.volume_verified && <Text type="success">所属卷已核对</Text>}</Space> },
      { title: '操作', render: (_, e) => e.kind === 'replace_published' ? '替换已发布章节' : e.kind === 'replace_scheduled' ? '修订正文并保留定时' : e.kind === 'replace_draft' ? '替换草稿并定时' : '定时新章节' },
      { title: '北京时间', render: (_, e) => e.scheduled_at ? e.scheduled_at.slice(0, 16).replace('T', ' ') : '修改提交后审核' },
      { title: '进度', render: (_, e) => <Space direction="vertical" size={0}><Tag color={e.state === 'verified' ? 'green' : e.error ? 'red' : 'blue'}>{releaseNames[e.state] || e.state}</Tag>{e.remote_status && <Text type="secondary">{e.remote_status}</Text>}{e.schedule_verified && <Text type="success">定时已核对</Text>}{e.error && <Text type="danger">{e.error}</Text>}</Space> },
      { title: '番茄章节 ID', dataIndex: 'remote_id', width: 190 },
    ]} />}
  </Space>;

  const feedback = <Space direction="vertical" size="large" style={{ width: '100%' }}>
    <Paragraph>读取已绑定作品的公开书评，提炼人物、节奏与设定方面的改进建议。当前支持最近一批书评；不会自动改写已确认大纲或已提交的章节。</Paragraph>
    <Button icon={<CommentOutlined />} type="primary" loading={busy === 'comments'} disabled={Boolean(busy) || !state.config.book_id} onClick={() => act('comments', () => fanqieApi.post(projectId, 'comments', { revision: data.revision }))}>读取书评并分析</Button>
    {state.suggestions && <Card title="读者反馈建议"><Paragraph style={{ whiteSpace: 'pre-wrap' }}>{state.suggestions}</Paragraph></Card>}
    <Card title="我决定采纳的改进意见">
      {state.guidance && <Paragraph>当前已采纳：{state.guidance}</Paragraph>}
      <Input.TextArea aria-label="采纳的读者建议" rows={4} value={guidance} onChange={e => setGuidance(e.target.value)} maxLength={8000} placeholder="从建议中挑选你认可的内容，例如：后续章节减少重复心理描写，用行动推进师徒关系。" />
      <Space style={{ marginTop: 12 }} wrap><Button disabled={disabled || !guidance.trim()} onClick={() => act('guidance', async () => { await fanqieApi.put(projectId, 'guidance', { revision: data.revision, message: guidance }); setGuidance(''); })}>保存为后续创作要求</Button><Text type="secondary">运行中请先暂停。只影响尚未生成的章节。</Text></Space>
    </Card>
    <List dataSource={state.comments} pagination={{ pageSize: 8 }} renderItem={c => <List.Item><Space direction="vertical"><Text>{c.text}</Text><Text type="secondary">评论 {c.id} · {c.likes} 赞</Text></Space></List.Item>} />
  </Space>;

  return <div className="fanqie-workbench">
    <Flex justify="space-between" align="center" wrap gap={12}><div><Title level={2} style={{ marginBottom: 4 }}><BookOutlined /> 青墨写作工作台</Title><Paragraph type="secondary">面向番茄小说的 AI 创作与连载工具。基于 <a href="https://github.com/xiamuceer-j/MuMuAINovel" target="_blank" rel="noopener noreferrer">MuMuAINovel</a> · <a href="https://github.com/YOIMIYA66/qingmo-fanqie-workbench/blob/main/LICENSE" target="_blank" rel="noopener noreferrer">GPL v3</a> · 非番茄官方产品。</Paragraph></div><Button icon={<ReloadOutlined />} disabled={Boolean(busy)} onClick={() => act('refresh', refresh)}>刷新状态</Button></Flex>
    {loadError && <Alert type="warning" message="暂时无法刷新进度，当前显示上次读取的状态" />}
    <Steps size="small" current={!state.sources.length ? 0 : !state.outline ? 1 : !confirmed ? 2 : 3} items={[{ title: '配置选题' }, { title: '筛选资料' }, { title: '讨论并确认大纲' }, { title: '连续创作与提交' }]} style={{ marginBottom: 24 }} />
    <Tabs activeKey={tab} onChange={setTab} items={[{ key: 'setup', label: '连接与选题', children: setup }, { key: 'sources', label: '素材库', children: sources }, { key: 'outline', label: '大纲与讨论', children: outline }, { key: 'writing', label: '自动创作', children: writing }, { key: 'release', label: '精修稿与定时发布', children: release }, { key: 'feedback', label: '读者反馈', children: feedback }]} />
    <Modal title="添加我的资料" open={sourceOpen} onCancel={() => setSourceOpen(false)} confirmLoading={busy === 'source'} onOk={() => act('source', async () => { const values = await sourceForm.validateFields(); await fanqieApi.post(projectId, 'sources', { ...values, revision: data.revision }); sourceForm.resetFields(); setSourceOpen(false); })}>
      <Form form={sourceForm} layout="vertical"><Form.Item name="title" label="资料名称" rules={[{ required: true }]}><Input maxLength={300} /></Form.Item><Form.Item name="url" label="来源链接（选填）"><Input /></Form.Item><Form.Item name="text" label="资料文本" rules={[{ required: true }]}><Input.TextArea rows={8} maxLength={30000} /></Form.Item></Form>
    </Modal>
    <Modal title={editing ? `编辑第 ${editing.number} 章细纲` : '编辑总纲与结局'} open={Boolean(planDraft)} width={780} onCancel={() => { setPlanDraft(null); setEditing(null); }} confirmLoading={busy === 'save-plan'} onOk={() => act('save-plan', async () => {
      if (!planDraft) return;
      let plan = planDraft.plan;
      if (editing) { const changed = await chapterForm.validateFields(); plan = { ...plan, chapters: plan.chapters.map(c => c.number === editing.number ? { ...c, ...changed } : c) }; }
      await fanqieApi.put(projectId, 'outline', { ...plan, revision: planDraft.revision }); setPlanDraft(null); setEditing(null);
    })}>
      {editing ? <Form form={chapterForm} layout="vertical"><Form.Item name="title" label="章节标题" rules={[{ required: true }]}><Input maxLength={100} /></Form.Item><Form.Item name="synopsis" label="这一章发生什么" rules={[{ required: true, min: 10 }]}><Input.TextArea rows={8} maxLength={3000} /></Form.Item></Form> : planDraft && <Space direction="vertical" style={{ width: '100%' }}><Text>总纲</Text><Input.TextArea rows={8} value={planDraft.plan.premise} onChange={e => setPlanDraft({ ...planDraft, plan: { ...planDraft.plan, premise: e.target.value } })} /><Text>结局</Text><Input.TextArea rows={4} value={planDraft.plan.ending} onChange={e => setPlanDraft({ ...planDraft, plan: { ...planDraft.plan, ending: e.target.value } })} /></Space>}
    </Modal>
    <Modal title={preview?.title} open={Boolean(preview)} footer={null} width={800} onCancel={() => setPreview(null)}><Paragraph style={{ whiteSpace: 'pre-wrap', maxHeight: '70vh', overflowY: 'auto', lineHeight: 1.9 }}>{preview?.content}</Paragraph></Modal>
  </div>;
}
