# 代码签名指南（Windows / macOS）

> 一句话结论：**签名由发布者（你）对自己的 exe 签一次；下载使用的用户什么都不用签、也不用装证书。**
> 用户系统只验证“签名有效 + 证书链到受信任根”，从而显示发布者名称并做篡改检测。

## 签名能解决什么、不能解决什么

- 能：不再显示“未知发布者”，而是显示你的名字/组织名；安装包被篡改会被发现。
- 不能：**不能保证签名后立刻没有 SmartScreen 警告。** Microsoft 自 2024 年起取消了 EV 证书的即时豁免，
  SmartScreen 信誉按“稳定的签名身份 + 下载量/时间”累积，新发布者前几周仍可能看到
  “Windows 已保护你的电脑”，用户需点“更多信息 → 仍要运行”。
- 未签名：公开分发会被 SmartScreen 强力拦截，企业环境可能直接封禁；所以公开分发建议签名。
- 自签名证书：只适合内网/开发测试。公开用户默认不信任自签证书，等同于未签名甚至更糟。

## Windows 的三种现实路径

| 路径 | 成本 | 适合谁 | 要点 |
|---|---|---|---|
| **SignPath Foundation（免费开源签名）** | 免费 | 开源项目（本项目推荐） | 需 OSI 许可（本项目 MIT）、公开仓库、持续维护、已有发布；证书签发给 SignPath Foundation，每版人工审批；需公开 Code signing policy、团队角色与审批流程 |
| Azure Artifact Signing（原 Trusted Signing） | 约 $9.99/月 | 商业/独立开发者 | CI 友好、无需 U 盾；但地区限制：个人目前仅限美国/加拿大，组织限美国、加拿大、欧盟、英国；中国主体个人目前不符合 |
| 传统 OV 代码签名证书（DigiCert / Sectigo / GlobalSign 或国内 CA 代理） | 约 $150–300/年 | 国内个人/公司 | 全球可用；PFX 或 CA 云签名工具；EV 约 $400+/年且多需 USB Token，除驱动/内核外没必要为“过 SmartScreen”多花钱 |

## 用 OV 证书给本项目的四个 exe 签名

前置：
1. 安装 Windows SDK（提供 `signtool.exe`），或安装证书 CA 提供的云签名工具。
2. 准备好证书文件（`.pfx`）。**私钥/证书文件不要提交到仓库**（`.gitignore` 已忽略 `*.pfx` 等）。
3. 先完成打包：

```powershell
python -m PyInstaller --noconfirm --clean packaging/aisentinel.spec
# 产物：dist/AISentinel.exe、dist/AISentinelw.exe、dist/AISentinelTray.exe、dist/AISentinelHook.exe
```

签名（用仓库自带脚本，四个 exe 逐个签并校验）：

```powershell
$env:AISENTINEL_CERT_PASSWORD = "你的证书密码"
.\scripts\sign_windows.ps1 -CertPath "D:\certs\aisentinel.pfx" -TimestampUrl "http://timestamp.digicert.com"
```

等价的核心命令（手工执行时）：

```powershell
signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 `
  /f D:\certs\aisentinel.pfx /p <密码> `
  dist\AISentinel.exe dist\AISentinelw.exe dist\AISentinelTray.exe dist\AISentinelHook.exe

signtool verify /pa /v dist\AISentinel.exe
signtool verify /pa /v dist\AISentinelw.exe
signtool verify /pa /v dist\AISentinelTray.exe
signtool verify /pa /v dist\AISentinelHook.exe
```

要点：
- **必须加时间戳**（`/tr` + `/td SHA256`），否则证书过期后签名会失效。
- 四个 exe 必须全部签；只签一部分，其余仍会显示未知发布者。
- 签完再计算并发布 SHA-256：

```powershell
Get-FileHash dist\*.exe -Algorithm SHA256 | Format-Table -AutoSize
```

- 私钥放 CI Secrets（如 GitHub Actions Secrets）或 CA 的云签名平台，不要放在源码里。
- 若使用 CA 的云签名/HSM，按其工具替换 `signtool /f` 部分即可，参数语义相同。

## 开源路线：SignPath Foundation（免费）

适合本项目（MIT 开源、无专有组件）的长期方案。申请前需要：

1. 把项目发布到公开 GitHub 仓库并打一个 Release（附上已构建的 exe，哪怕暂时未签名）。
2. 在 README/主页准备「Code signing policy」小节，写明：
   - 由 SignPath Foundation 提供免费签名（证书签发给 SignPath Foundation，作为发布者显示）；
   - 团队成员与角色：Authors（可直接提交）、Reviewers（审查外部 PR）、Approvers（批准每次签名）；
   - 每次 Release 的签名需由 Approver 人工批准；
   - 隐私声明：本工具默认不向任何第三方上传数据（仅使用本机状态文件与日志）。
3. 到 <https://signpath.org/apply.html> 提交仓库地址、下载页、功能说明与许可证。
4. 获批后在 SignPath 配置项目、签名策略与 Artifact Configuration，并接入 GitHub Actions
   （`signpath/github-action-submit-signing-request`）：
   `submit-signing-request` → `await-release` / 下载签名产物，然后再发布 Release。

> 注意：证书主体是 SignPath Foundation 而非个人；审批由基金会与项目 Approver 共同约束；
> 申请不保证获批。

## macOS：没有“买第三方 CA”这条路

macOS 的 Gatekeeper 只认 Apple 签发的 Developer ID，必须通过 Apple 开发者账号：

1. 加入 Apple Developer Program（$99/年）。
2. 在开发者后台创建 `Developer ID Application` 证书并导入钥匙串。
3. 打包 `.app` 后签名并开启 Hardened Runtime：

```bash
codesign --force --deep --options runtime --timestamp \
  --sign "Developer ID Application: <你的名字> (TEAMID)" dist/AISentinel.app
```

4. 公证（notarize）并装订票据：

```bash
ditto -c -k --keepParent dist/AISentinel.app dist/AISentinel.zip
xcrun notarytool submit dist/AISentinel.zip --apple-id <apple-id> --team-id <TEAMID> --password <app专用密码> --wait
xcrun stapler staple dist/AISentinel.app
```

未签名/未公证的 macOS 应用，用户首次打开会看到“无法验证开发者”，需要右键 → 打开；
免费开源分发也可以暂不签名，但必须在下载页明确写清这一操作步骤。

## 发布前检查清单

- [ ] 四个 exe 都完成签名且 `signtool verify` 通过（或 macOS `codesign --verify --deep --strict` + `spctl -a -vv`）
- [ ] 所有文件都带时间戳
- [ ] 源码仓库与构建产物中不包含任何私钥/证书文件
- [ ] 发布页给出 SHA-256 与版本号
- [ ] 告知用户：新发布者初期 SmartScreen 仍可能提示“更多信息 → 仍要运行”，属正常信誉积累过程
