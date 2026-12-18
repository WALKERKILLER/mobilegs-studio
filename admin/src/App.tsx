import { useCallback, useEffect, useMemo, useState } from "react"
import {
  BookOpen,
  Cpu,
  Layers3,
  LayoutDashboard,
  LoaderCircle,
  LogOut,
  Monitor,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  Shield,
  Sun,
} from "lucide-react"
import {
  AdminApi,
  type CaptureLimits,
  type NodePayload,
  type NodeRecord,
  type ProbeResult,
  type SceneSummary,
} from "@/api"
import { isRunningStage, TRAINER_LABELS } from "@/lib/format"
import { OverviewPage } from "@/components/overview/OverviewPage"
import { NodesPage } from "@/components/nodes/NodesPage"
import { NodeFormDialog } from "@/components/nodes/NodeFormDialog"
import { ProvisionDialog } from "@/components/nodes/ProvisionDialog"
import { OnboardingGuide } from "@/components/nodes/OnboardingGuide"
import { ScenesPage } from "@/components/scenes/ScenesPage"
import { SceneDetailSheet } from "@/components/scenes/SceneDetailSheet"
import { NewSceneDialog } from "@/components/scenes/NewSceneDialog"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/primitives"

type TabId = "overview" | "nodes" | "scenes" | "guide"
type ThemeMode = "system" | "light" | "dark"

function useTheme() {
  const [mode, setMode] = useState<ThemeMode>(() => {
    const saved = localStorage.getItem("mgs-console-theme")
    return saved === "light" || saved === "dark" || saved === "system" ? saved : "system"
  })

  useEffect(() => {
    localStorage.setItem("mgs-console-theme", mode)
    const root = document.documentElement
    const media = window.matchMedia("(prefers-color-scheme: dark)")
    const apply = () => {
      const dark = mode === "dark" || (mode === "system" && media.matches)
      root.classList.toggle("dark", dark)
    }
    apply()
    media.addEventListener("change", apply)
    return () => media.removeEventListener("change", apply)
  }, [mode])

  const cycle = () =>
    setMode((m) => (m === "system" ? "light" : m === "light" ? "dark" : "system"))

  return { mode, cycle }
}

const PAGE_META: Record<TabId, { title: string; subtitle: string }> = {
  overview: {
    title: "运行概览",
    subtitle: "集群算力容量、实时重建队列与近期 3DGS 场景状态",
  },
  nodes: {
    title: "算力集群",
    subtitle: "通过 SSH 自动部署或直连方式管理多台 GPU 算力单元",
  },
  scenes: {
    title: "任务与场景",
    subtitle: "管理重建队列、查看实时训练快照与 3D 离线产物",
  },
  guide: {
    title: "接入向导",
    subtitle: "独立环境准备脚本与本地 SSH 加密隧道接入指引",
  },
}

export function App() {
  const { mode: themeMode, cycle: cycleTheme } = useTheme()
  const [key, setKey] = useState("")
  const [entry, setEntry] = useState("")
  const [tab, setTab] = useState<TabId>("overview")
  const [collapsed, setCollapsed] = useState(false)

  const [nodes, setNodes] = useState<NodeRecord[]>([])
  const [scenes, setScenes] = useState<SceneSummary[]>([])
  const [limits, setLimits] = useState<CaptureLimits | null>(null)
  const [probes, setProbes] = useState<Record<string, ProbeResult>>({})

  const [notice, setNotice] = useState("")
  const [problem, setProblem] = useState("")
  const [pollError, setPollError] = useState("")
  const [dialogError, setDialogError] = useState("")
  const [busy, setBusy] = useState(false)
  const [refreshing, setRefreshing] = useState(false)

  // Modal & drawer state
  const [nodeDialog, setNodeDialog] = useState<{ open: boolean; node: NodeRecord | null }>({
    open: false,
    node: null,
  })
  const [provisionNode, setProvisionNode] = useState<NodeRecord | null>(null)
  const [newSceneOpen, setNewSceneOpen] = useState(false)
  const [inspectSceneId, setInspectSceneId] = useState<string | null>(null)

  const handleUnauthorized = useCallback(() => {
    setKey("")
    setProblem("管理员凭据已失效，请重新登录。")
  }, [])

  const api = useMemo(
    () => (key ? new AdminApi(key, handleUnauthorized) : null),
    [key, handleUnauthorized]
  )
  const activeApiRef = useMemo(() => ({ current: api }), [])
  activeApiRef.current = api

  const refresh = useCallback(async () => {
    const cur = api
    if (!cur) return
    setRefreshing(true)
    try {
      const [n, s] = await Promise.all([
        cur.json<NodeRecord[]>("nodes"),
        cur.json<SceneSummary[]>("scenes"),
      ])
      if (activeApiRef.current !== cur) return
      setNodes(n)
      setScenes(s)
      setPollError("")
    } catch (e) {
      if (activeApiRef.current !== cur) return
      setPollError(e instanceof Error ? e.message : "刷新失败")
    } finally {
      if (activeApiRef.current === cur) setRefreshing(false)
    }
  }, [api, activeApiRef])

  const probeNode = useCallback(
    async (n: NodeRecord) => {
      const cur = api
      if (!cur) return
      setProbes((v) => ({ ...v, [n.id]: { state: "testing", text: "正在探测…" } }))
      try {
        const info = await cur.json<{
          connected: boolean
          trainer?: string
          pruning?: boolean
          busy?: boolean
          active_run?: string | null
          gpu?: ProbeResult["gpu"]
          splat_gpu?: string | null
        }>(`nodes/${n.id}/probe`, "POST")
        if (activeApiRef.current !== cur) return
        const trainerLabel = info.trainer
          ? TRAINER_LABELS[info.trainer] ?? info.trainer
          : "Worker"
        setProbes((v) => ({
          ...v,
          [n.id]: {
            state: "ok",
            text: info.busy ? `在线 · 计算中 (${trainerLabel})` : `在线 · 空闲 (${trainerLabel})`,
            trainer: info.trainer,
            pruning: info.pruning,
            busy: info.busy,
            active_run: info.active_run,
            gpu: info.gpu,
            splat_gpu: info.splat_gpu,
          },
        }))
      } catch (e) {
        if (activeApiRef.current !== cur) return
        setProbes((v) => ({
          ...v,
          [n.id]: {
            state: "fail",
            text: e instanceof Error ? e.message : "无法连接",
          },
        }))
      }
    },
    [api, activeApiRef]
  )

  useEffect(() => {
    if (!api) return
    let alive = true
    void (async () => {
      try {
        const [n, s, lim] = await Promise.all([
          api.json<NodeRecord[]>("nodes"),
          api.json<SceneSummary[]>("scenes"),
          api.json<CaptureLimits>("capture-limits").catch(() => null),
        ])
        if (!alive) return
        setNodes(n)
        setScenes(s)
        if (lim) setLimits(lim)
        setProblem("")
        // Opportunistically probe nodes that have credentials ready
        for (const item of n) {
          if (item.has_credential && (item.transport === "direct" || item.tunnel_active)) {
            void probeNode(item)
          }
        }
      } catch (e) {
        if (alive) setProblem(e instanceof Error ? e.message : "加载控制台数据失败")
      }
    })()

    const timer = setInterval(() => {
      void refresh()
    }, 4000)
    return () => {
      alive = false
      clearInterval(timer)
    }
  }, [api, refresh, probeNode])

  useEffect(() => {
    if (!notice) return
    const t = setTimeout(() => setNotice(""), 4500)
    return () => clearTimeout(t)
  }, [notice])

  async function act(fn: () => Promise<void>) {
    setBusy(true)
    setProblem("")
    try {
      await fn()
    } catch (e) {
      setProblem(e instanceof Error ? e.message : "操作未完成，请重试")
    } finally {
      setBusy(false)
    }
  }

  async function handleLogin(token: string) {
    setBusy(true)
    setProblem("")
    try {
      const testApi = new AdminApi(token, () => {})
      await testApi.json("nodes")
      setKey(token)
      setEntry("")
    } catch (e) {
      setProblem(e instanceof Error ? e.message : "凭据验证失败")
    } finally {
      setBusy(false)
    }
  }

  async function handleSaveNode(
    payload: NodePayload,
    options: { id?: string; sshPassword?: string; deployNow?: boolean }
  ) {
    if (!api) return
    setBusy(true)
    setDialogError("")
    try {
      const res = await api.json<{ id: string; origin: string }>(
        options.id ? `nodes/${options.id}` : "nodes",
        options.id ? "PUT" : "POST",
        payload
      )
      setNodeDialog({ open: false, node: null })
      const freshNodes = await api.json<NodeRecord[]>("nodes")
      setNodes(freshNodes)
      const saved = freshNodes.find((n) => n.id === res.id) ?? null
      if (options.deployNow && saved && saved.transport === "ssh") {
        await api.json(`nodes/${saved.id}/provision`, "POST", {
          ssh_password: options.sshPassword || undefined,
          credential: payload.credential || undefined,
        })
        setProvisionNode(saved)
        setNotice(`已登记「${payload.name}」，正在执行远端自动部署与隧道建立…`)
      } else {
        setNotice(`已保存节点「${payload.name}」`)
      }
    } catch (e) {
      setDialogError(e instanceof Error ? e.message : "保存节点失败")
    } finally {
      setBusy(false)
    }
  }

  const ThemeIcon = themeMode === "light" ? Sun : themeMode === "dark" ? Moon : Monitor

  if (!key || !api) {
    return (
      <div className="flex min-h-dvh flex-col items-center justify-center bg-background p-6">
        <div className="absolute top-4 right-4">
          <Button variant="ghost" size="icon-sm" onClick={cycleTheme} aria-label="切换主题">
            <ThemeIcon className="size-4" />
          </Button>
        </div>
        <Card className="w-full max-w-[380px] gap-4 py-6">
          <CardHeader className="px-6">
            <div className="mb-2 flex items-center gap-2.5">
              <img
                src="/icon.svg"
                width={28}
                height={28}
                alt=""
                className="rounded-md border"
              />
              <div>
                <div className="text-sm font-semibold leading-none">MobileGS Console</div>
                <div className="mt-1 text-[11px] text-muted-foreground">
                  3DGS 算力调度与重建中台
                </div>
              </div>
            </div>
            <CardTitle className="text-lg">管理员登录</CardTitle>
            <CardDescription className="text-xs">
              输入本地控制面 API 进程配置的管理员凭据（<code className="font-mono">MGS_ADMIN_KEY</code>）。
            </CardDescription>
          </CardHeader>
          <CardContent className="px-6">
            <form
              className="space-y-4"
              onSubmit={(e) => {
                e.preventDefault()
                void handleLogin(entry)
              }}
            >
              <div className="space-y-1.5">
                <Label htmlFor="admin-key">管理员凭据</Label>
                <Input
                  id="admin-key"
                  type="password"
                  required
                  autoFocus
                  autoComplete="current-password"
                  placeholder="输入 MGS_ADMIN_KEY"
                  value={entry}
                  onChange={(e) => setEntry(e.target.value)}
                />
              </div>
              {problem && (
                <div
                  role="alert"
                  className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
                >
                  {problem}
                </div>
              )}
              <Button className="w-full" disabled={busy}>
                {busy ? (
                  <LoaderCircle className="size-4 animate-spin" />
                ) : (
                  <Shield className="size-4" />
                )}
                {busy ? "正在验证…" : "进入控制台"}
              </Button>
            </form>
          </CardContent>
        </Card>
      </div>
    )
  }

  const runningCount = scenes.filter((s) => isRunningStage(s.stage)).length
  const navItems: { id: TabId; label: string; icon: typeof Cpu; count?: number }[] = [
    { id: "overview", label: "运行概览", icon: LayoutDashboard },
    { id: "nodes", label: "算力集群", icon: Cpu, count: nodes.length },
    { id: "scenes", label: "任务与场景", icon: Layers3, count: runningCount || scenes.length },
    { id: "guide", label: "接入向导", icon: BookOpen },
  ]
  const meta = PAGE_META[tab]

  return (
    <div className="flex min-h-dvh bg-background text-foreground">
      {/* Collapsible Ops Sidebar */}
      <aside
        className={`sticky top-0 flex h-dvh shrink-0 flex-col border-r bg-sidebar text-sidebar-foreground transition-[width] duration-200 ${
          collapsed ? "w-[60px]" : "w-[232px]"
        }`}
      >
        <div className="flex h-14 items-center justify-between border-b border-sidebar-border px-3">
          <div className="flex items-center gap-2.5 overflow-hidden">
            <img
              src="/icon.svg"
              width={26}
              height={26}
              alt=""
              className="shrink-0 rounded-md border"
            />
            {!collapsed && (
              <div className="min-w-0">
                <div className="truncate text-sm font-semibold leading-none">MobileGS</div>
                <div className="mt-0.5 truncate font-mono text-[10px] text-muted-foreground">
                  Ops Console
                </div>
              </div>
            )}
          </div>
          <Button
            variant="ghost"
            size="icon-xs"
            onClick={() => setCollapsed((c) => !c)}
            aria-label={collapsed ? "展开侧边栏" : "折叠侧边栏"}
          >
            {collapsed ? (
              <PanelLeftOpen className="size-4" />
            ) : (
              <PanelLeftClose className="size-4" />
            )}
          </Button>
        </div>

        <nav className="flex-1 space-y-1 p-2" aria-label="控制台导航">
          {navItems.map((item) => {
            const Icon = item.icon
            const active = tab === item.id
            return (
              <button
                key={item.id}
                type="button"
                aria-current={active ? "page" : undefined}
                title={collapsed ? item.label : undefined}
                onClick={() => setTab(item.id)}
                className={`flex h-9 w-full items-center gap-2.5 rounded-md px-2.5 text-xs font-medium transition-colors ${
                  active
                    ? "bg-accent text-accent-foreground shadow-2xs"
                    : "text-muted-foreground hover:bg-accent/60 hover:text-foreground"
                }`}
              >
                <Icon className="size-4 shrink-0" />
                {!collapsed && <span className="truncate">{item.label}</span>}
                {!collapsed && item.count !== undefined && item.count > 0 && (
                  <span className="ml-auto rounded bg-background px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground tabular-nums border">
                    {item.count}
                  </span>
                )}
              </button>
            )
          })}
        </nav>

        <div className="border-t border-sidebar-border p-2">
          <button
            type="button"
            title={collapsed ? "退出登录" : undefined}
            onClick={() => {
              activeApiRef.current = null
              setKey("")
              setNodes([])
              setScenes([])
              setProbes({})
              setProblem("")
              setPollError("")
              setInspectSceneId(null)
              setProvisionNode(null)
            }}
            className="flex h-9 w-full items-center gap-2.5 rounded-md px-2.5 text-xs font-medium text-muted-foreground transition-colors hover:bg-accent hover:text-foreground"
          >
            <LogOut className="size-4 shrink-0" />
            {!collapsed && <span>退出登录</span>}
          </button>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between gap-4 border-b bg-card/90 px-6 backdrop-blur">
          <div className="min-w-0">
            <h1 className="truncate text-sm font-semibold tracking-tight">{meta.title}</h1>
            <p className="hidden truncate text-[11px] text-muted-foreground sm:block">
              {meta.subtitle}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <span className="hidden items-center gap-1.5 rounded-full border bg-muted/50 px-2.5 py-1 font-mono text-[11px] text-muted-foreground md:inline-flex">
              <span className="size-1.5 rounded-full bg-emerald-500" />
              API 已连接 · {runningCount} 运行中
            </span>
            <Button
              variant="outline"
              size="xs"
              disabled={refreshing}
              onClick={() => void refresh()}
            >
              <RefreshCw className={`size-3 ${refreshing ? "animate-spin" : ""}`} />
              刷新
            </Button>
            <Button
              variant="ghost"
              size="icon-xs"
              onClick={cycleTheme}
              title={`切换外观（当前：${themeMode}）`}
              aria-label="切换主题"
            >
              <ThemeIcon className="size-4" />
            </Button>
          </div>
        </header>

        <main className="mx-auto w-full max-w-[1320px] flex-1 space-y-4 p-6">
          {(problem || pollError || notice) && (
            <div
              role={problem || pollError ? "alert" : "status"}
              className={`rounded-md border px-3.5 py-2.5 text-xs ${
                problem || pollError
                  ? "border-destructive/40 bg-destructive/10 text-destructive"
                  : "border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300"
              }`}
            >
              {problem || pollError || notice}
            </div>
          )}

          {tab === "overview" && (
            <OverviewPage
              nodes={nodes}
              scenes={scenes}
              probes={probes}
              onNavigate={setTab}
              onAddNode={() => {
                setProblem("")
                setNodeDialog({ open: true, node: null })
              }}
              onNewScene={() => setNewSceneOpen(true)}
              onInspectScene={setInspectSceneId}
            />
          )}

          {tab === "nodes" && (
            <NodesPage
              nodes={nodes}
              probes={probes}
              busy={busy}
              onAdd={() => {
                setProblem("")
                setNodeDialog({ open: true, node: null })
              }}
              onEdit={(n) => {
                setProblem("")
                setNodeDialog({ open: true, node: n })
              }}
              onDelete={(n) =>
                void act(async () => {
                  await api.json(`nodes/${n.id}`, "DELETE")
                  await refresh()
                  setNotice(`已移除节点「${n.name}」`)
                })
              }
              onToggleEnabled={(n, enabled) =>
                void act(async () => {
                  await api.json(`nodes/${n.id}`, "PUT", {
                    name: n.name,
                    transport: n.transport,
                    origin: n.transport === "direct" ? n.origin : undefined,
                    ssh: n.transport === "ssh" ? n.ssh : undefined,
                    enabled,
                  })
                  await refresh()
                })
              }
              onProbe={(n) => void probeNode(n)}
              onProbeAll={() => {
                for (const n of nodes) void probeNode(n)
              }}
              onOpenProvision={(n) => setProvisionNode(n)}
              onTunnel={(n, action, password) =>
                void act(async () => {
                  await api.json(`nodes/${n.id}/tunnel`, "POST", {
                    action,
                    ssh_password: password,
                  })
                  await refresh()
                  setNotice(
                    action === "connect"
                      ? `已建立节点「${n.name}」的本地 SSH 隧道`
                      : `已断开节点「${n.name}」的 SSH 隧道`
                  )
                  if (action === "connect") void probeNode(n)
                })
              }
              onInspectScene={setInspectSceneId}
            />
          )}

          {tab === "scenes" && (
            <ScenesPage
              scenes={scenes}
              nodes={nodes}
              busy={busy}
              onNewScene={() => setNewSceneOpen(true)}
              onInspect={setInspectSceneId}
              onCancel={(s) => {
                if (!confirm(`停止重建「${s.name}」？当前进度不会保留，之后可以重试。`)) return
                void act(async () => {
                  await api.json(`scenes/${s.id}/cancel`, "POST")
                  await refresh()
                })
              }}
              onRetry={(s) =>
                void act(async () => {
                  await api.json(`scenes/${s.id}/retry`, "POST")
                  await refresh()
                })
              }
              onDelete={(s) => {
                if (!confirm(`永久删除场景「${s.name}」及其产物文件？`)) return
                void act(async () => {
                  await api.json(`scenes/${s.id}`, "DELETE")
                  await refresh()
                  setNotice(`已删除场景「${s.name}」`)
                })
              }}
            />
          )}

          {tab === "guide" && (
            <OnboardingGuide
              onOpenAddNode={() => {
                setProblem("")
                setNodeDialog({ open: true, node: null })
              }}
            />
          )}
        </main>
      </div>

      {/* Dialogs & Drawers */}
      {nodeDialog.open && (
        <NodeFormDialog
          key={nodeDialog.node?.id ?? "new"}
          open={nodeDialog.open}
          node={nodeDialog.node}
          busy={busy}
          error={dialogError}
          onSave={(payload, opts) => void handleSaveNode(payload, opts)}
          onClose={() => {
            setNodeDialog({ open: false, node: null })
            setDialogError("")
          }}
        />
      )}

      {provisionNode && (
        <ProvisionDialog
          key={provisionNode.id}
          api={api}
          node={provisionNode}
          onClose={() => setProvisionNode(null)}
          onDone={() => {
            void refresh()
            void probeNode(provisionNode)
          }}
        />
      )}

      {newSceneOpen && (
        <NewSceneDialog
          open={newSceneOpen}
          api={api}
          limits={limits}
          onClose={() => setNewSceneOpen(false)}
          onCreated={(sceneId) => {
            void refresh()
            setInspectSceneId(sceneId)
            setNotice("素材上传完成，已加入重建队列")
          }}
        />
      )}

      <SceneDetailSheet
        api={api}
        sceneId={inspectSceneId}
        nodes={nodes}
        onClose={() => setInspectSceneId(null)}
        onChanged={() => void refresh()}
      />
    </div>
  )
}
