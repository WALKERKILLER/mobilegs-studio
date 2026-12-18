import { useState } from "react"
import {
  Cable,
  Cpu,
  Link2,
  Link2Off,
  LoaderCircle,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Terminal,
  Trash2,
} from "lucide-react"
import type { NodeRecord, ProbeResult } from "@/api"
import { STAGE_LABELS, TRAINER_LABELS } from "@/lib/format"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Progress } from "@/components/ui/primitives"
import { Switch } from "@/components/ui/switch"
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table"

export function NodesPage({
  nodes,
  probes,
  busy,
  onAdd,
  onEdit,
  onDelete,
  onToggleEnabled,
  onProbe,
  onProbeAll,
  onOpenProvision,
  onTunnel,
  onInspectScene,
}: {
  nodes: NodeRecord[]
  probes: Record<string, ProbeResult>
  busy: boolean
  onAdd: () => void
  onEdit: (node: NodeRecord) => void
  onDelete: (node: NodeRecord) => void
  onToggleEnabled: (node: NodeRecord, enabled: boolean) => void
  onProbe: (node: NodeRecord) => void
  onProbeAll: () => void
  onOpenProvision: (node: NodeRecord) => void
  onTunnel: (node: NodeRecord, action: "connect" | "disconnect", password?: string) => void
  onInspectScene: (sceneId: string) => void
}) {
  const [query, setQuery] = useState("")
  const [tunnelPassFor, setTunnelPassFor] = useState<string | null>(null)
  const [tunnelPass, setTunnelPass] = useState("")

  const filtered = nodes.filter((n) => {
    const q = query.trim().toLowerCase()
    if (!q) return true
    return (
      n.name.toLowerCase().includes(q) ||
      n.origin.toLowerCase().includes(q) ||
      (n.ssh?.host.toLowerCase().includes(q) ?? false)
    )
  })

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="relative w-full max-w-xs">
          <Search className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
          <Input
            placeholder="搜索节点名称、主机或端口…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="pl-8 text-xs"
          />
        </div>
        <div className="flex items-center gap-2">
          {nodes.length > 0 && (
            <Button variant="outline" size="sm" onClick={onProbeAll}>
              <RefreshCw className="size-3.5" />
              批量探测
            </Button>
          )}
          <Button size="sm" onClick={onAdd}>
            <Plus className="size-3.5" />
            接入算力节点
          </Button>
        </div>
      </div>

      <Card className="py-0 overflow-hidden">
        <CardContent className="p-0">
          {filtered.length > 0 ? (
            <Table>
              <TableHeader>
                <TableRow className="bg-muted/40">
                  <TableHead>节点与接入通道</TableHead>
                  <TableHead>硬件与能力</TableHead>
                  <TableHead>连接与任务状态</TableHead>
                  <TableHead>调度开关</TableHead>
                  <TableHead className="text-right">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {filtered.map((n) => {
                  const p = probes[n.id]
                  const gpu = p?.gpu
                  const vramPct =
                    gpu?.memory_total_mb && gpu.memory_used_mb !== undefined
                      ? Math.round((gpu.memory_used_mb / gpu.memory_total_mb) * 100)
                      : null

                  return (
                    <TableRow key={n.id}>
                      <TableCell>
                        <div className="flex items-center gap-2">
                          <span className="font-semibold text-foreground">{n.name}</span>
                          <Badge variant={n.transport === "ssh" ? "secondary" : "outline"} className="text-[10px]">
                            {n.transport === "ssh" ? "SSH 隧道" : "直连"}
                          </Badge>
                          {!n.has_credential && (
                            <Badge variant="destructive" className="text-[10px]">
                              缺凭据
                            </Badge>
                          )}
                        </div>
                        <div className="mt-1 font-mono text-[11px] text-muted-foreground">
                          {n.transport === "ssh" && n.ssh ? (
                            <>
                              {n.ssh.user}@{n.ssh.host}:{n.ssh.port}
                              {n.ssh.gpu_index ? ` · GPU ${n.ssh.gpu_index}` : ""}
                              {" → "}
                              {n.origin}
                            </>
                          ) : (
                            n.origin
                          )}
                        </div>
                      </TableCell>

                      <TableCell>
                        {gpu ? (
                          <div className="min-w-[170px] space-y-1">
                            <div className="truncate text-xs font-medium">{gpu.name}</div>
                            {vramPct !== null && (
                              <div className="space-y-0.5">
                                <Progress value={vramPct} className="h-1" />
                                <div className="flex justify-between font-mono text-[10px] text-muted-foreground tabular-nums">
                                  <span>
                                    {(gpu.memory_used_mb! / 1024).toFixed(1)} /{" "}
                                    {(gpu.memory_total_mb! / 1024).toFixed(1)} GiB
                                  </span>
                                  {gpu.utilization !== undefined && <span>GPU {gpu.utilization}%</span>}
                                </div>
                              </div>
                            )}
                          </div>
                        ) : (
                          <div className="text-xs text-muted-foreground">
                            {p?.trainer
                              ? TRAINER_LABELS[p.trainer] ?? p.trainer
                              : "点击探测读取 GPU"}
                          </div>
                        )}
                        {p?.state === "ok" && (
                          <div className="mt-1 flex flex-wrap gap-1">
                            {p.trainer && (
                              <Badge variant="outline" className="text-[10px]">
                                {TRAINER_LABELS[p.trainer] ?? p.trainer}
                              </Badge>
                            )}
                            {p.pruning && (
                              <Badge variant="outline" className="text-[10px]">
                                PUP 剪枝
                              </Badge>
                            )}
                            {p.splat_gpu && p.splat_gpu !== "cpu" && (
                              <Badge variant="outline" className="text-[10px]">
                                WebGPU #{p.splat_gpu}
                              </Badge>
                            )}
                          </div>
                        )}
                      </TableCell>

                      <TableCell>
                        <div className="space-y-1">
                          <div className="flex items-center gap-1.5 text-xs">
                            <span
                              className={`size-2 rounded-full ${
                                p?.state === "ok"
                                  ? "bg-emerald-500"
                                  : p?.state === "fail"
                                    ? "bg-destructive"
                                    : p?.state === "testing"
                                      ? "bg-blue-500 animate-pulse"
                                      : n.tunnel_active
                                        ? "bg-emerald-500/70"
                                        : "bg-muted-foreground/40"
                              }`}
                            />
                            <span className={p?.state === "fail" ? "text-destructive" : ""}>
                              {p?.text ??
                                (n.transport === "ssh"
                                  ? n.tunnel_active
                                    ? "隧道已联通（未探测）"
                                    : "隧道未连接"
                                  : "尚未探测")}
                            </span>
                          </div>
                          {n.active_scene && (
                            <button
                              type="button"
                              onClick={() => onInspectScene(n.active_scene!.id)}
                              className="inline-flex items-center gap-1 rounded bg-blue-500/10 px-1.5 py-0.5 text-[11px] font-medium text-blue-700 hover:bg-blue-500/20 dark:text-blue-300"
                            >
                              运行中：{n.active_scene.name}（{STAGE_LABELS[n.active_scene.stage] ?? n.active_scene.stage}）
                            </button>
                          )}
                        </div>
                      </TableCell>

                      <TableCell>
                        <div className="flex items-center gap-2">
                          <Switch
                            checked={n.enabled}
                            disabled={busy}
                            onCheckedChange={(checked) => onToggleEnabled(n, checked)}
                            aria-label={`切换节点「${n.name}」调度状态`}
                          />
                          <span className="text-xs text-muted-foreground">
                            {n.enabled ? "接单中" : "已暂停"}
                          </span>
                        </div>
                      </TableCell>

                      <TableCell className="text-right">
                        <div className="inline-flex flex-wrap items-center justify-end gap-1">
                          {n.transport === "ssh" && (
                            <>
                              <Button
                                size="xs"
                                variant="secondary"
                                onClick={() => onOpenProvision(n)}
                              >
                                <Terminal className="size-3" />
                                部署
                              </Button>
                              {n.tunnel_active ? (
                                <Button
                                  size="xs"
                                  variant="outline"
                                  disabled={busy}
                                  onClick={() => onTunnel(n, "disconnect")}
                                >
                                  <Link2Off className="size-3" />
                                  断隧道
                                </Button>
                              ) : (
                                <Button
                                  size="xs"
                                  variant="outline"
                                  disabled={busy}
                                  onClick={() => {
                                    if (n.ssh?.key_path) {
                                      onTunnel(n, "connect")
                                    } else {
                                      setTunnelPassFor(tunnelPassFor === n.id ? null : n.id)
                                      setTunnelPass("")
                                    }
                                  }}
                                >
                                  <Link2 className="size-3" />
                                  连隧道
                                </Button>
                              )}
                            </>
                          )}
                          <Button
                            size="xs"
                            variant="outline"
                            disabled={p?.state === "testing"}
                            onClick={() => onProbe(n)}
                          >
                            {p?.state === "testing" ? (
                              <LoaderCircle className="size-3 animate-spin" />
                            ) : (
                              <Cable className="size-3" />
                            )}
                            探测
                          </Button>
                          <Button
                            size="icon-xs"
                            variant="ghost"
                            aria-label={`编辑「${n.name}」`}
                            onClick={() => onEdit(n)}
                          >
                            <Pencil className="size-3.5" />
                          </Button>
                          <Button
                            size="icon-xs"
                            variant="ghost"
                            className="text-destructive hover:bg-destructive/10 hover:text-destructive"
                            aria-label={`删除「${n.name}」`}
                            disabled={busy || Boolean(n.active_scene)}
                            title={n.active_scene ? "节点运行中，请先停止任务" : "删除节点"}
                            onClick={() => {
                              if (!confirm(`删除算力节点「${n.name}」？若存在托管 SSH 隧道会一并关闭。`)) {
                                return
                              }
                              onDelete(n)
                            }}
                          >
                            <Trash2 className="size-3.5" />
                          </Button>
                        </div>

                        {tunnelPassFor === n.id && (
                          <form
                            className="mt-2 flex items-center justify-end gap-1.5"
                            onSubmit={(e) => {
                              e.preventDefault()
                              onTunnel(n, "connect", tunnelPass || undefined)
                              setTunnelPassFor(null)
                              setTunnelPass("")
                            }}
                          >
                            <Input
                              type="password"
                              placeholder="SSH 密码（免密私钥可留空）"
                              className="h-7 w-48 text-xs"
                              value={tunnelPass}
                              onChange={(e) => setTunnelPass(e.target.value)}
                              autoFocus
                            />
                            <Button size="xs" type="submit">
                              建立
                            </Button>
                          </form>
                        )}
                      </TableCell>
                    </TableRow>
                  )
                })}
              </TableBody>
            </Table>
          ) : (
            <div className="flex flex-col items-center justify-center gap-2 py-16 text-center">
              <div className="flex size-10 items-center justify-center rounded-lg border bg-muted">
                <Cpu className="size-5 text-muted-foreground" />
              </div>
              <p className="text-sm font-medium">
                {nodes.length === 0 ? "还没有接入算力节点" : "没有匹配的节点"}
              </p>
              <p className="max-w-sm text-xs text-muted-foreground">
                填写租用 GPU 服务器的 SSH 连接信息即可自动准备环境并建立加密隧道，或直连已有 Worker。
              </p>
              {nodes.length === 0 && (
                <Button size="sm" className="mt-2" onClick={onAdd}>
                  <Plus className="size-3.5" />
                  接入第一个算力节点
                </Button>
              )}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  )
}
