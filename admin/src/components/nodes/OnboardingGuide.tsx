import { useState } from "react"
import { Check, Copy, Cpu, Network, ShieldCheck, Terminal } from "lucide-react"
import { buildManualCommands, copyToClipboard } from "@/lib/format"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/primitives"

function CopyBlock({ title, code }: { title: string; code: string }) {
  const [copied, setCopied] = useState(false)
  return (
    <div className="overflow-hidden rounded-lg border bg-zinc-950 text-zinc-100">
      <div className="flex items-center justify-between border-b border-zinc-800 px-3 py-2">
        <span className="text-xs font-medium text-zinc-300">{title}</span>
        <Button
          type="button"
          size="xs"
          variant="ghost"
          className="text-zinc-300 hover:bg-zinc-800 hover:text-white"
          onClick={() => {
            void copyToClipboard(code).then((ok) => {
              if (!ok) return
              setCopied(true)
              setTimeout(() => setCopied(false), 1800)
            })
          }}
        >
          {copied ? <Check className="size-3" /> : <Copy className="size-3" />}
          {copied ? "已复制" : "复制"}
        </Button>
      </div>
      <pre className="overflow-x-auto p-3 font-mono text-xs leading-relaxed text-zinc-200">
        {code}
      </pre>
    </div>
  )
}

export function OnboardingGuide({ onOpenAddNode }: { onOpenAddNode: () => void }) {
  const [host, setHost] = useState("connect.westb.seetacloud.com")
  const [port, setPort] = useState(31245)
  const [user, setUser] = useState("root")
  const [gpuIndex, setGpuIndex] = useState("0")
  const [remotePort, setRemotePort] = useState(9000)
  const [localPort, setLocalPort] = useState(19000)
  const [remoteDir, setRemoteDir] = useState("~/mobilegs-worker")

  const { bootstrap, tunnel } = buildManualCommands({
    host,
    port,
    user,
    remotePort,
    localPort,
    gpuIndex,
    remoteDir,
  })

  return (
    <div className="space-y-6">
      <div className="grid gap-4 md:grid-cols-3">
        <Card className="py-4">
          <CardHeader className="px-4 pb-2">
            <CardTitle className="flex items-center gap-2 text-sm">
              <Network className="size-4 text-muted-foreground" />
              本地中控 + N 节点调度
            </CardTitle>
          </CardHeader>
          <CardContent className="px-4 text-xs text-muted-foreground">
            API 与 Web 控制台运行在你本地电脑，通过加密 SSH 隧道把 N 台云端/实验室 GPU 机映射为本机回环地址，按队列自动并行派发。
          </CardContent>
        </Card>
        <Card className="py-4">
          <CardHeader className="px-4 pb-2">
            <CardTitle className="flex items-center gap-2 text-sm">
              <Cpu className="size-4 text-muted-foreground" />
              多卡主机拆分为多单元
            </CardTitle>
          </CardHeader>
          <CardContent className="px-4 text-xs text-muted-foreground">
            租到多卡服务器时，为同一主机分别添加 GPU 0（端口 9000）与 GPU 1（端口 9001），即可并行训练多个 3DGS 场景。
          </CardContent>
        </Card>
        <Card className="py-4">
          <CardHeader className="px-4 pb-2">
            <CardTitle className="flex items-center gap-2 text-sm">
              <ShieldCheck className="size-4 text-muted-foreground" />
              零公网端口暴露
            </CardTitle>
          </CardHeader>
          <CardContent className="px-4 text-xs text-muted-foreground">
            远端 Worker 仅监听 127.0.0.1，凭据写入 0600 文件且绝不入库或回传给手机客户端。
          </CardContent>
        </Card>
      </div>

      <Card className="py-5">
        <CardHeader className="px-5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <CardTitle className="flex items-center gap-2 text-base">
                <Terminal className="size-4" />
                手动一键脚本生成器（
                <code className="font-mono text-sm">scripts/bootstrap-worker.sh</code>）
              </CardTitle>
              <CardDescription className="mt-1">
                既可以直接在「算力集群」点「接入节点」由控制台自动 SSH 部署，也可以复制下方命令在算力服务器终端手动执行。
              </CardDescription>
            </div>
            <Button size="sm" onClick={onOpenAddNode}>
              直接通过控制台 SSH 接入
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-4 px-5">
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
            <div className="space-y-1 sm:col-span-2">
              <Label>服务器地址</Label>
              <Input className="font-mono text-xs" value={host} onChange={(e) => setHost(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label>SSH 端口</Label>
              <Input
                type="number"
                className="font-mono text-xs tabular-nums"
                value={port}
                onChange={(e) => setPort(Number(e.target.value) || 22)}
              />
            </div>
            <div className="space-y-1">
              <Label>用户名</Label>
              <Input className="font-mono text-xs" value={user} onChange={(e) => setUser(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label>GPU 编号</Label>
              <Input className="font-mono text-xs" placeholder="0" value={gpuIndex} onChange={(e) => setGpuIndex(e.target.value)} />
            </div>
            <div className="space-y-1">
              <Label>远端 / 本地端口</Label>
              <div className="flex gap-1.5">
                <Input
                  type="number"
                  className="font-mono text-xs tabular-nums"
                  value={remotePort}
                  onChange={(e) => setRemotePort(Number(e.target.value) || 9000)}
                />
                <Input
                  type="number"
                  className="font-mono text-xs tabular-nums"
                  value={localPort}
                  onChange={(e) => setLocalPort(Number(e.target.value) || 19000)}
                />
              </div>
            </div>
          </div>

          <div className="space-y-1">
            <Label>远端安装目录</Label>
            <Input
              className="max-w-sm font-mono text-xs"
              value={remoteDir}
              onChange={(e) => setRemoteDir(e.target.value)}
            />
          </div>

          <CopyBlock title="步骤 1 · 远端 GPU 机一键准备环境（Brush v0.3.0 + COLMAP + FFmpeg + splat-transform）" code={bootstrap} />
          <CopyBlock title="步骤 2 · 本机建立 SSH 加密隧道（然后可在「直连 Worker」登记 http://127.0.0.1:<本地端口>）" code={tunnel} />
        </CardContent>
      </Card>
    </div>
  )
}
