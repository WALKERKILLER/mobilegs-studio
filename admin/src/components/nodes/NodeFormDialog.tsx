import { type FormEvent, useState } from "react"
import { KeyRound, Server, Terminal, Wand2 } from "lucide-react"
import type { NodePayload, NodeRecord, SshConfig } from "@/api"
import { parseSshSnippet } from "@/lib/format"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/primitives"
import { Switch } from "@/components/ui/switch"
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"

const DEFAULT_SSH: SshConfig = {
  host: "",
  port: 22,
  user: "root",
  key_path: "",
  gpu_index: "",
  remote_port: 9000,
  remote_dir: "~/mobilegs-worker",
  local_port: null,
}

export function NodeFormDialog({
  open,
  node,
  busy,
  error,
  onSave,
  onClose,
}: {
  open: boolean
  node: NodeRecord | null
  busy: boolean
  error: string
  onSave: (
    payload: NodePayload,
    options: { id?: string; sshPassword?: string; deployNow?: boolean }
  ) => void
  onClose: () => void
}) {
  const isEdit = Boolean(node?.id)
  const [transport, setTransport] = useState<"ssh" | "direct">(
    node?.transport ?? "ssh"
  )
  const [name, setName] = useState(node?.name ?? "")
  const [origin, setOrigin] = useState(node?.origin ?? "")
  const [enabled, setEnabled] = useState(node?.enabled ?? true)
  const [credential, setCredential] = useState("")
  const [ssh, setSsh] = useState<SshConfig>(node?.ssh ? { ...DEFAULT_SSH, ...node.ssh } : DEFAULT_SSH)
  const [snippet, setSnippet] = useState("")
  const [sshPassword, setSshPassword] = useState("")
  const [deployNow, setDeployNow] = useState(!isEdit)

  function applySnippet() {
    const parsed = parseSshSnippet(snippet)
    if (!parsed) return
    setSsh((prev) => ({
      ...prev,
      host: parsed.host ?? prev.host,
      port: parsed.port ?? prev.port,
      user: parsed.user ?? prev.user,
    }))
    if (!name && parsed.host) {
      setName(parsed.host.split(".")[0])
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault()
    if (transport === "ssh") {
      const cleanSsh: SshConfig = {
        host: ssh.host.trim(),
        port: Number(ssh.port) || 22,
        user: ssh.user.trim() || "root",
        key_path: ssh.key_path?.trim() || null,
        gpu_index: ssh.gpu_index?.trim() || null,
        remote_port: Number(ssh.remote_port) || 9000,
        remote_dir: ssh.remote_dir.trim() || "~/mobilegs-worker",
        local_port: ssh.local_port ? Number(ssh.local_port) : null,
      }
      onSave(
        {
          name: name.trim(),
          transport: "ssh",
          enabled,
          credential: credential.trim() || undefined,
          ssh: cleanSsh,
        },
        {
          id: node?.id,
          sshPassword: sshPassword || undefined,
          deployNow: !isEdit && deployNow,
        }
      )
      return
    }
    onSave(
      {
        name: name.trim(),
        transport: "direct",
        origin: origin.trim(),
        enabled,
        credential: credential.trim() || undefined,
      },
      { id: node?.id }
    )
  }

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="max-w-[600px]">
        <DialogHeader>
          <DialogTitle>{isEdit ? `编辑算力节点 · ${node?.name}` : "接入算力节点"}</DialogTitle>
          <DialogDescription>
            本地控制台可同时调度多台远程 GPU 服务器；SSH 模式自动建立加密回环隧道，无需暴露公网端口。
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSubmit} className="flex flex-1 flex-col overflow-hidden">
          <div className="flex-1 space-y-4 overflow-y-auto px-5 py-4">
            <Tabs
              value={transport}
              onValueChange={(v) => setTransport(v as "ssh" | "direct")}
            >
              <TabsList className="grid w-full grid-cols-2">
                <TabsTrigger value="ssh">
                  <Terminal className="size-3.5" />
                  SSH 算力服务器（推荐）
                </TabsTrigger>
                <TabsTrigger value="direct">
                  <Server className="size-3.5" />
                  直连 Worker
                </TabsTrigger>
              </TabsList>

              <div className="mt-3 space-y-1.5">
                <Label htmlFor="node-name">节点名称</Label>
                <Input
                  id="node-name"
                  required
                  autoFocus
                  maxLength={80}
                  placeholder="例如：AutoDL 4090-卡0 / 实验室主机"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </div>

              <TabsContent value="ssh" className="mt-3 space-y-4">
                <div className="rounded-md border bg-muted/40 p-3 space-y-2">
                  <div className="flex items-center justify-between">
                    <Label htmlFor="ssh-snippet" className="flex items-center gap-1.5 text-muted-foreground">
                      <Wand2 className="size-3.5" />
                      快捷粘贴云平台 SSH 登录命令（可选）
                    </Label>
                    <Button
                      type="button"
                      variant="secondary"
                      size="xs"
                      disabled={!parseSshSnippet(snippet)}
                      onClick={applySnippet}
                    >
                      自动解析
                    </Button>
                  </div>
                  <Input
                    id="ssh-snippet"
                    className="font-mono text-xs"
                    placeholder="ssh -p 31245 root@connect.westb.seetacloud.com"
                    value={snippet}
                    onChange={(e) => setSnippet(e.target.value)}
                  />
                </div>

                <div className="grid grid-cols-12 gap-3">
                  <div className="col-span-6 space-y-1.5">
                    <Label htmlFor="ssh-host">服务器地址 (Host / IP)</Label>
                    <Input
                      id="ssh-host"
                      required={transport === "ssh"}
                      className="font-mono text-xs"
                      placeholder="connect.westb.seetacloud.com"
                      value={ssh.host}
                      onChange={(e) => setSsh({ ...ssh, host: e.target.value })}
                    />
                  </div>
                  <div className="col-span-3 space-y-1.5">
                    <Label htmlFor="ssh-port">SSH 端口</Label>
                    <Input
                      id="ssh-port"
                      type="number"
                      min={1}
                      max={65535}
                      required={transport === "ssh"}
                      className="font-mono text-xs tabular-nums"
                      value={ssh.port}
                      onChange={(e) => setSsh({ ...ssh, port: Number(e.target.value) })}
                    />
                  </div>
                  <div className="col-span-3 space-y-1.5">
                    <Label htmlFor="ssh-user">用户名</Label>
                    <Input
                      id="ssh-user"
                      required={transport === "ssh"}
                      className="font-mono text-xs"
                      placeholder="root"
                      value={ssh.user}
                      onChange={(e) => setSsh({ ...ssh, user: e.target.value })}
                    />
                  </div>
                </div>

                <div className={isEdit ? "space-y-1.5" : "grid grid-cols-2 gap-3"}>
                  <div className="space-y-1.5">
                    <Label htmlFor="ssh-key">本机 SSH 私钥路径（优先）</Label>
                    <Input
                      id="ssh-key"
                      className="font-mono text-xs"
                      placeholder="留空则用默认 ~/.ssh/id_* 或密码"
                      value={ssh.key_path ?? ""}
                      onChange={(e) => setSsh({ ...ssh, key_path: e.target.value })}
                    />
                  </div>
                  {!isEdit && (
                    <div className="space-y-1.5">
                      <Label htmlFor="ssh-pass">一次性 SSH 密码（不落盘）</Label>
                      <Input
                        id="ssh-pass"
                        type="password"
                        autoComplete="off"
                        placeholder="若使用密码登录可在此填写"
                        value={sshPassword}
                        onChange={(e) => setSshPassword(e.target.value)}
                      />
                    </div>
                  )}
                </div>

                <div className="grid grid-cols-12 gap-3">
                  <div className="col-span-3 space-y-1.5">
                    <Label htmlFor="ssh-gpu">GPU 编号</Label>
                    <Input
                      id="ssh-gpu"
                      className="font-mono text-xs"
                      placeholder="全部 / 0"
                      value={ssh.gpu_index ?? ""}
                      onChange={(e) => setSsh({ ...ssh, gpu_index: e.target.value })}
                    />
                  </div>
                  <div className="col-span-3 space-y-1.5">
                    <Label htmlFor="ssh-rport">远端端口</Label>
                    <Input
                      id="ssh-rport"
                      type="number"
                      min={1024}
                      max={65535}
                      className="font-mono text-xs tabular-nums"
                      value={ssh.remote_port}
                      onChange={(e) =>
                        setSsh({ ...ssh, remote_port: Number(e.target.value) })
                      }
                    />
                  </div>
                  <div className="col-span-6 space-y-1.5">
                    <Label htmlFor="ssh-rdir">远端部署目录</Label>
                    <Input
                      id="ssh-rdir"
                      className="font-mono text-xs"
                      value={ssh.remote_dir}
                      onChange={(e) => setSsh({ ...ssh, remote_dir: e.target.value })}
                    />
                  </div>
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="ssh-cred" className="flex items-center gap-1.5">
                    <KeyRound className="size-3.5 text-muted-foreground" />
                    Worker 凭据 (MGS_WORKER_KEY)
                  </Label>
                  <Input
                    id="ssh-cred"
                    type="password"
                    autoComplete="off"
                    placeholder={
                      isEdit
                        ? "留空则沿用当前内存凭据"
                        : "留空则自动生成强随机凭据并写入远端 0600 文件"
                    }
                    value={credential}
                    onChange={(e) => setCredential(e.target.value)}
                  />
                </div>

                {!isEdit && (
                  <div className="flex items-center justify-between rounded-md border bg-muted/30 px-3 py-2.5">
                    <div>
                      <p className="text-xs font-medium">保存后立即自动准备环境并建立隧道</p>
                      <p className="text-[11px] text-muted-foreground">
                        上传运行包、安装 Brush / COLMAP / splat-transform、拉起远端 Worker 与本地加密映射
                      </p>
                    </div>
                    <Switch checked={deployNow} onCheckedChange={setDeployNow} />
                  </div>
                )}
              </TabsContent>

              <TabsContent value="direct" className="mt-3 space-y-4">
                <div className="space-y-1.5">
                  <Label htmlFor="direct-origin">Worker 源地址</Label>
                  <Input
                    id="direct-origin"
                    type="url"
                    required={transport === "direct"}
                    className="font-mono text-xs"
                    placeholder="https://gpu.example.org 或 http://127.0.0.1:9000"
                    value={origin}
                    onChange={(e) => setOrigin(e.target.value)}
                  />
                  <p className="text-[11px] text-muted-foreground">
                    远程直连须使用 HTTPS；同机或手动 SSH 隧道可填 http://127.0.0.1:&lt;port&gt;。
                  </p>
                </div>

                <div className="space-y-1.5">
                  <Label htmlFor="direct-cred">节点凭据 (MGS_WORKER_KEY)</Label>
                  <Input
                    id="direct-cred"
                    type="password"
                    autoComplete="off"
                    placeholder={isEdit ? "留空则沿用当前凭据" : "填写 Worker 启动时注入的 MGS_WORKER_KEY"}
                    value={credential}
                    onChange={(e) => setCredential(e.target.value)}
                  />
                  <p className="text-[11px] text-muted-foreground">
                    凭据只驻留在 API 进程内存中，不写入 SQLite 数据库。
                  </p>
                </div>
              </TabsContent>
            </Tabs>

            <div className="flex items-center justify-between rounded-md border px-3 py-2.5">
              <div>
                <p className="text-xs font-medium">参与任务调度</p>
                <p className="text-[11px] text-muted-foreground">
                  开启后调度器会自动向此节点派发排队中的 3DGS 重建任务
                </p>
              </div>
              <Switch checked={enabled} onCheckedChange={setEnabled} />
            </div>

            {error && (
              <div
                role="alert"
                className="rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
              >
                {error}
              </div>
            )}
          </div>

          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              取消
            </Button>
            <Button type="submit" disabled={busy}>
              {busy
                ? "正在保存…"
                : !isEdit && transport === "ssh" && deployNow
                  ? "保存并自动部署"
                  : "保存节点"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
