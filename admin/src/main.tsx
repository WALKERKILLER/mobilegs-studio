import {
  type FormEvent,
  type ReactNode,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";
import { createRoot } from "react-dom/client";
import {
  Cable,
  Cpu,
  Layers3,
  LoaderCircle,
  LogOut,
  Pencil,
  Plus,
  RotateCw,
  Square,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Card, CardContent } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import "./style.css";

type Node = { id: string; name: string; origin: string; enabled: boolean };
type Scene = {
  id: string;
  name: string;
  stage: string;
  error: string | null;
  created: string;
};
type Probe = { state: "testing" | "ok" | "fail"; text: string };

const stages: Record<string, string> = {
  draft: "上传未完成",
  queued: "排队中",
  dispatching: "发送素材",
  selecting: "挑选关键帧",
  poses: "计算相机位置",
  training: "训练 Gaussian",
  packing: "生成查看器",
  ready: "已完成",
  failed: "重建失败",
  canceled: "已停止",
};
const pipeline = [
  "queued",
  "dispatching",
  "selecting",
  "poses",
  "training",
  "packing",
];
const blank: Node = { id: "", name: "", origin: "", enabled: true };
const trainers: Record<string, string> = {
  brush: "Brush",
  splatfacto: "Splatfacto",
};

function formatCreated(utc: string) {
  const time = new Date(utc.replace(" ", "T") + "Z");
  return Number.isNaN(time.getTime())
    ? utc
    : new Intl.DateTimeFormat("zh-CN", {
      month: "numeric",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    }).format(time);
}

function Brand() {
  return (
    <div className="brand">
      <img src="/icon.svg" width={28} height={28} alt="" />
      <span>
        MobileGS <small>Studio</small>
      </span>
    </div>
  );
}

function NodeDialog({
  node,
  busy,
  error,
  onSave,
  onClose,
}: {
  node: Node;
  busy: boolean;
  error: string;
  onSave: (node: Node, credential: string) => void;
  onClose: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const [form, setForm] = useState(node);
  const [credential, setCredential] = useState("");
  useEffect(() => ref.current?.showModal(), []);
  function submit(e: FormEvent) {
    e.preventDefault();
    onSave(form, credential);
  }
  return (
    <dialog ref={ref} className="sheet" onClose={onClose} aria-labelledby="node-title">
      <form onSubmit={submit}>
        <h2 id="node-title">{node.id ? `编辑「${node.name}」` : "添加算力节点"}</h2>
        <label>
          节点名称
          <Input
            required
            autoFocus
            maxLength={80}
            placeholder="例如：实验室 4090"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
          />
        </label>
        <label>
          Worker 地址
          <Input
            type="url"
            required
            placeholder="https://gpu.example.org"
            value={form.origin}
            aria-describedby="origin-help"
            onChange={(e) => setForm({ ...form, origin: e.target.value })}
          />
          <small id="origin-help">
            远程节点请使用 HTTPS。同一台机器调试可填 http://127.0.0.1:9000。
          </small>
        </label>
        <label>
          节点凭据
          <Input
            type="password"
            autoComplete="off"
            placeholder={node.id ? "留空则沿用当前凭据" : "Worker 的 MGS_WORKER_KEY"}
            value={credential}
            onChange={(e) => setCredential(e.target.value)}
          />
          <small>凭据只保存在 API 进程内存中，API 重启后需要重新填写。</small>
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={form.enabled}
            onChange={(e) => setForm({ ...form, enabled: e.target.checked })}
          />
          接收新的重建任务
        </label>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="actions">
          <Button type="button" variant="ghost" onClick={() => ref.current?.close()}>
            取消
          </Button>
          <Button disabled={busy}>{busy ? "正在保存…" : "保存节点"}</Button>
        </div>
      </form>
    </dialog>
  );
}

function Empty({ icon: Icon, title, body, action }: {
  icon: typeof Cpu;
  title: string;
  body: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      <span className="empty-icon"><Icon size={22} aria-hidden /></span>
      <h2>{title}</h2>
      <p>{body}</p>
      {action}
    </div>
  );
}

function App() {
  const [key, setKey] = useState("");
  const [entry, setEntry] = useState("");
  const [nodes, setNodes] = useState<Node[]>([]);
  const [scenes, setScenes] = useState<Scene[]>([]);
  const [editing, setEditing] = useState<Node | null>(null);
  const [notice, setNotice] = useState("");
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<"nodes" | "jobs">("nodes");
  const [probes, setProbes] = useState<Record<string, Probe>>({});

  const request = useCallback(
    async (path: string, method = "GET", body?: unknown, token = key) => {
      const r = await fetch("/v1/admin/" + path, {
        method,
        headers: {
          Authorization: `Bearer ${token}`,
          "Content-Type": "application/json",
        },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      if (!r.ok) {
        const data = await r.json().catch(() => ({}));
        if (r.status === 401 && token === key) setKey("");
        const detail = Array.isArray(data.detail)
          ? data.detail[0]?.msg?.replace(/^Value error, /, "")
          : data.detail;
        throw Error(
          typeof detail === "string" ? detail : `服务器没有完成请求（${r.status}）`,
        );
      }
      return r.json();
    },
    [key],
  );

  const refresh = useCallback(async () => {
    const [n, s] = await Promise.all([request("nodes"), request("scenes")]);
    setNodes(n);
    setScenes(s);
  }, [request]);

  useEffect(() => {
    if (!key) return;
    let alive = true;
    const load = () =>
      refresh().then(
        () => alive && setProblem(""),
        (e) => alive && setProblem(e.message),
      );
    void load();
    const timer = setInterval(load, 5000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [key, refresh]);

  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), 4000);
    return () => clearTimeout(timer);
  }, [notice]);

  async function act(fn: () => Promise<void>) {
    setBusy(true);
    setProblem("");
    try {
      await fn();
    } catch (e) {
      setProblem(e instanceof Error ? e.message : "操作没有完成，请重试");
    } finally {
      setBusy(false);
    }
  }

  async function probe(n: Node) {
    setProbes((v) => ({ ...v, [n.id]: { state: "testing", text: "正在测试…" } }));
    try {
      const info = await request(`nodes/${n.id}/probe`, "POST");
      const text = `可以连接 · ${trainers[info.trainer] ?? info.trainer ?? "Worker"}`;
      setProbes((v) => ({ ...v, [n.id]: { state: "ok", text } }));
    } catch (e) {
      const text = e instanceof Error ? e.message : "无法连接";
      setProbes((v) => ({ ...v, [n.id]: { state: "fail", text } }));
    }
  }

  function save(node: Node, credential: string) {
    void act(async () => {
      await request(node.id ? `nodes/${node.id}` : "nodes", node.id ? "PUT" : "POST", {
        ...node,
        credential: credential || undefined,
      });
      setProbes({});
      setEditing(null);
      await refresh();
      setNotice(`已保存「${node.name}」，可以测试连接了`);
    });
  }

  if (!key) {
    return (
      <main className="login">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void act(async () => {
              await request("nodes", "GET", undefined, entry);
              setKey(entry);
              setEntry("");
            });
          }}
        >
          <Brand />
          <h1>登录控制台</h1>
          <p className="lede">输入 API 进程配置的管理员凭据（MGS_ADMIN_KEY）。</p>
          <label>
            管理员凭据
            <Input
              type="password"
              required
              autoFocus
              autoComplete="current-password"
              value={entry}
              aria-invalid={!!problem}
              onChange={(e) => setEntry(e.target.value)}
            />
          </label>
          {problem && <p className="error" role="alert">{problem}</p>}
          <Button size="lg" disabled={busy}>{busy ? "正在验证…" : "登录"}</Button>
        </form>
      </main>
    );
  }

  const moving = scenes.filter((s) => pipeline.includes(s.stage));
  const failed = scenes.filter((s) => s.stage === "failed");
  const stats = [
    { label: "接收任务的节点", value: nodes.filter((n) => n.enabled).length },
    { label: "排队与重建中", value: moving.length },
    { label: "已完成场景", value: scenes.filter((s) => s.stage === "ready").length },
  ];
  const page = tab === "nodes"
    ? { title: "算力节点", lede: "登记运行 Worker 的 GPU 机器。每个节点一次处理一个重建。" }
    : { title: "重建任务", lede: "小组成员从手机提交的场景按提交顺序排队。" };

  return (
    <div className="shell">
      <aside>
        <Brand />
        <nav aria-label="控制台">
          {([
            ["nodes", "算力节点", Cpu, nodes.length],
            ["jobs", "重建任务", Layers3, moving.length],
          ] as const).map(([id, label, Icon, count]) => (
            <button
              key={id}
              type="button"
              aria-current={tab === id ? "page" : undefined}
              onClick={() => setTab(id)}
            >
              <Icon size={18} aria-hidden />
              {label}
              {count > 0 && <span className="count">{count}</span>}
            </button>
          ))}
        </nav>
        <button
          type="button"
          className="logout"
          onClick={() => {
            setKey("");
            setEditing(null);
            setNodes([]);
            setScenes([]);
            setProbes({});
          }}
        >
          <LogOut size={16} aria-hidden /><span>退出登录</span>
        </button>
      </aside>
      <main className="content">
        <header>
          <div>
            <h1>{page.title}</h1>
            <p className="lede">{page.lede}</p>
          </div>
          {tab === "nodes" && nodes.length > 0 && (
            <Button onClick={() => setEditing(blank)}>
              <Plus aria-hidden />添加节点
            </Button>
          )}
        </header>
        <section className="stats" aria-label="运行概况">
          {stats.map((s) => (
            <div key={s.label} className="stat">
              <span>{s.label}</span>
              <strong>{s.value}</strong>
            </div>
          ))}
        </section>
        <div className="feedback" role="status">
          {problem
            ? <p className="error">{problem}</p>
            : notice && <p className="notice">{notice}</p>}
          {!problem && tab === "jobs" && failed.length > 0 && (
            <p className="hint">有 {failed.length} 个重建失败，失败原因写在阶段下方。</p>
          )}
        </div>
        <Card>
          <CardContent>
            {tab === "nodes"
              ? nodes.length
                ? (
                  <Table>
                    <TableHeader>
                      <TableRow>
                        <TableHead>节点</TableHead>
                        <TableHead>调度</TableHead>
                        <TableHead>连接</TableHead>
                        <TableHead className="end"><span className="sr-only">操作</span></TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {nodes.map((n) => {
                        const p = probes[n.id];
                        return (
                          <TableRow key={n.id}>
                            <TableCell>
                              <b>{n.name}</b>
                              <code>{n.origin}</code>
                            </TableCell>
                            <TableCell>
                              <Badge variant={n.enabled ? "secondary" : "outline"}>
                                {n.enabled ? "接收任务" : "已暂停"}
                              </Badge>
                            </TableCell>
                            <TableCell>
                              <span className={`probe ${p?.state ?? "idle"}`}>
                                {p?.text ?? "尚未测试"}
                              </span>
                            </TableCell>
                            <TableCell className="end">
                              <div className="row-actions">
                                <Button
                                  variant="outline"
                                  size="sm"
                                  disabled={p?.state === "testing"}
                                  onClick={() => void probe(n)}
                                >
                                  {p?.state === "testing"
                                    ? <LoaderCircle className="spin" aria-hidden />
                                    : <Cable aria-hidden />}
                                  测试连接
                                </Button>
                                <Button
                                  variant="ghost"
                                  size="icon-sm"
                                  aria-label={`编辑「${n.name}」`}
                                  title="编辑节点"
                                  onClick={() => {
                                    setProblem("");
                                    setEditing({ ...n });
                                  }}
                                >
                                  <Pencil aria-hidden />
                                </Button>
                              </div>
                            </TableCell>
                          </TableRow>
                        );
                      })}
                    </TableBody>
                  </Table>
                )
                : (
                  <Empty
                    icon={Cpu}
                    title="还没有算力节点"
                    body="添加一台运行 Worker 的机器，排队中的重建就会开始。"
                    action={
                      <Button onClick={() => setEditing(blank)}>
                        <Plus aria-hidden />添加节点
                      </Button>
                    }
                  />
                )
              : scenes.length
              ? (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>场景</TableHead>
                      <TableHead>阶段</TableHead>
                      <TableHead>提交时间</TableHead>
                      <TableHead className="end"><span className="sr-only">操作</span></TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {scenes.map((s) => (
                      <TableRow key={s.id}>
                        <TableCell><b>{s.name}</b></TableCell>
                        <TableCell>
                          <span className={`stage ${s.stage}`} data-moving={pipeline.includes(s.stage) || undefined}>
                            {stages[s.stage] ?? s.stage}
                            {pipeline.includes(s.stage) &&
                              ` · ${pipeline.indexOf(s.stage) + 1}/${pipeline.length}`}
                          </span>
                          {s.error && <small className={s.stage === "failed" ? "reason failed" : "reason"}>{s.error}</small>}
                        </TableCell>
                        <TableCell className="time">{formatCreated(s.created)}</TableCell>
                        <TableCell className="end">
                          {pipeline.includes(s.stage) && (
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={busy}
                              onClick={() => {
                                if (!confirm(`停止重建「${s.name}」？当前进度不会保留，之后可以重试。`)) return;
                                void act(async () => {
                                  await request(`scenes/${s.id}/cancel`, "POST");
                                  await refresh();
                                });
                              }}
                            >
                              <Square aria-hidden />停止重建
                            </Button>
                          )}
                          {(s.stage === "failed" || s.stage === "canceled") && (
                            <Button
                              size="sm"
                              variant="secondary"
                              disabled={busy}
                              onClick={() =>
                                void act(async () => {
                                  await request(`scenes/${s.id}/retry`, "POST");
                                  await refresh();
                                })}
                            >
                              <RotateCw aria-hidden />重试
                            </Button>
                          )}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )
              : (
                <Empty
                  icon={Layers3}
                  title="还没有重建任务"
                  body="在手机 App 中新建场景后，处理进度会显示在这里。"
                />
              )}
          </CardContent>
        </Card>
      </main>
      {editing && (
        <NodeDialog
          node={editing}
          busy={busy}
          error={problem}
          onSave={save}
          onClose={() => {
            setEditing(null);
            setProblem("");
          }}
        />
      )}
    </div>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
