# 发布与 Android 签名

MobileGS Studio 以 GitHub Release 分发四个可独立安装的 APK、管理后台静态站点和 API / Worker 源码包。每版的 `SHA256SUMS` 覆盖这六个文件。面向使用者的变更记录写在 Release 正文，技术取舍保存在[决策目录](decisions/)。提交标题采用 `type(scope): subject` 格式，合并提交除外。可选的 [commit-msg 校验](../scripts/verify-commit-msg.mjs) 由维护者自行启用。

## 选择 Android 安装包

常见的 64 位安卓手机选 `MobileGS-Studio-X.Y.Z-arm64-v8a.apk`。32 位 ARM 设备选 `armeabi-v7a`，x86_64 设备或模拟器选 `x86_64`。不确定架构时可选 `universal`，或用 `adb shell getprop ro.product.cpu.abilist` 查看设备支持的架构顺序。每台设备只需安装一个文件。四个包使用相同的应用 ID、发行证书和版本号，方便从通用包切换到对应架构的包。

## 版本和晋级

| 操作 | 来源 | 结果 |
| --- | --- | --- |
| `draft` | 通过 `integration-gate` 的 `dev` HEAD | 创建 `vX.Y.Z-rc.N`，同时设置 draft 和 prerelease，上传签名 APK、两个归档和校验清单 |
| `prerelease` | 已签名且仍属于 `dev` 历史的草稿 | 回读七份文件，核对每个 APK 的原生库架构、包名、版本、证书和文件哈希，然后公开同一份候选版 |
| `stable` | 已公开的 RC 经[晋级 PR](branches.md)进入 `main` | 核对两个门控及所有交付源码，原样复制七份文件到 `vX.Y.Z` 再公开 |

Android 显示版本 `X.Y.Z`。`versionCode` 按 `((X × 100 + Y) × 100 + Z) × 100 + N` 计算，各版本分量为 0–99，N 为 1–99。每次修改候选内容都递增 N。正式版沿用已验证 RC 的包和版本号。中途上传失败可以用原文件重试，已有文件内容冲突时命令停止。

## 运行 GitHub Actions

在 Actions 中选择 [Release MobileGS Studio](../.github/workflows/release.yml)。测试候选使用 `dev`、`draft` 和候选标签。发布公开预览时选择 `dev`、`prerelease` 和同一标签。晋级 PR 合入 `main` 后，选择 `main`、`stable` 和已公开的候选标签。命令行创建测试草稿的示例：

```sh
gh workflow run release.yml --ref dev -f action=draft -f candidate=v0.1.0-rc.2
```

## 从受信机器发版

在仓库根目录使用已登录的 `gh`、Python 3.11 以上及 Android Build Tools 36.0.0，设置 `ANDROID_HOME`，先 `git fetch origin`。在 `dev` 运行 [Build release candidate](../.github/workflows/release-candidate.yml)，输入候选标签，下载 `candidate-<sha>-<tag>` 到 `bundle/`。包中包含同一提交的四个未签名 release APK、控制台、服务端和 `SOURCE_COMMIT`。

在持有项目 PKCS12 的受信机器上签名。`MOBILEGS_KEYSTORE` 指向密钥库，`apksigner` 在终端中提示输入密码。对同一候选只签一次，保留原始签名产物供重试。

```sh
for apk in bundle/*.apk; do
  "$ANDROID_HOME/build-tools/36.0.0/apksigner" sign --ks "$MOBILEGS_KEYSTORE" --ks-key-alias mobilegs --v4-signing-enabled false "$apk" || exit 1
done
(cd bundle && sha256sum -- *.apk console.tar.gz services.tar.gz > SHA256SUMS)
python scripts/release.py draft v0.1.0-rc.2 --assets bundle
```

登录 GitHub 后在草稿页下载 APK 验机，并编辑本版说明。决定对外发布候选版时执行第一行。晋级 PR 合入且本地检出最新 `main` 后，第二行预检，最后一行创建正式版。

```sh
python scripts/release.py prerelease v0.1.0-rc.2
python scripts/release.py check-stable v0.1.0-rc.2
python scripts/release.py stable v0.1.0-rc.2
```

## 签名保管与恢复

`mobile-release` GitHub Environment 仅允许 `dev`、`main` 分支进入。`ANDROID_RELEASE_PKCS12` 保存密钥库的 Base64，`ANDROID_RELEASE_PASSWORD` 保存口令，`ANDROID_RELEASE_CERT_SHA256` 保存公开指纹。每个交付 APK 必须匹配[仓库证书指纹](../mobile/android/release-cert.sha256)。签名端和 Release 写入端的自动化边界见[签名与发布规格](specs/0002-release-signing.md)。

恢复时，从维护者的离线备份取回原 PKCS12 和配套加密口令，按备份中的 `README.txt` 恢复同一组 Environment secrets。用 `keytool -exportcert -alias mobilegs -keystore "$MOBILEGS_KEYSTORE" | sha256sum` 与仓库指纹比对。签名密钥丢失时暂停同包名发版，重新生成的密钥无法覆盖用户已安装的版本。
