# synthrt-package-index

[synthrt](https://github.com/diffscope/synthrt) 各发布渠道的包索引。

[English](../README.md)

synthrt 加载包，而这些包来自 release 页面：[wolf](https://github.com/diffscope/wolf) 发布语言资源和 G2P 模块，[otter](https://github.com/diffscope/otter) 发布分析模型。每个 release 在压缩包旁边带一个 `manifest.json`，但那个清单只描述该 release 自己的包。想知道所有 release 上加起来有哪些包，消费方只能自己遍历 release 列表，这意味着每个渠道一次 API 往返，而且各渠道的 tag 命名方式还不一样。

本仓库把这次遍历的结果存成纯 JSON。编辑器读一个小文件就知道有哪些渠道，再读每渠道一个文件就知道有哪些包的哪些版本，以及每个版本声明了什么。这里的东西不在构建期拉取，也不是程序。

## 本仓库只存元数据

这里不存压缩包，也不做镜像。每个 `downloadUrl` 都指向上游渠道仓库的 GitHub release 资产。本仓库是发布元数据的一种便利缓存，不是分发渠道，也不是备用源。

## 数据来源

| 渠道 | 仓库 | tag 命名 | release 资产 |
| --- | --- | --- | --- |
| `wolf` | [diffscope/wolf](https://github.com/diffscope/wolf) | `lang-v1.0.0.0`（四段） | `manifest.json` 加每包一个 zip |
| `otter` | [diffscope/otter](https://github.com/diffscope/otter) | `models-v0.1`（省略尾零） | `manifest.json` 加每包一个 zip |

渠道之间 tag 命名不同，同一渠道内也可能变化，所以索引里没有任何字段是从解析 tag 得来的。版本取自 release 清单声明的 `version` 字段，`sourceRelease` 原样保留 tag，因为下载 URL 依赖它的确切文本。

## 文件

```
index.json            根索引：有哪些渠道、各渠道清单在哪
wolf.json             wolf 所有 release 上的全部包版本
otter.json            otter 所有 release 上的全部包版本
scripts/sync.py       从上游重新生成上面三个文件
docs/README.zh_CN.md  本文件
```

## 结构

### `index.json`

消费方发现渠道只需要这一个文件。它不列包。

| 字段 | 含义 |
| --- | --- |
| `schemaVersion` | 整数，当前为 `1`。发生不兼容变化时递增。 |
| `ref` | `url` 字段指向的分支。 |
| `channels[]` | 每渠道一项，按 `name` 排序。 |
| `channels[].name` | 渠道名，与文件名一致。 |
| `channels[].file` | 渠道文件名，相对本仓库根。 |
| `channels[].url` | 该文件在 `ref` 上的规范 raw URL。 |
| `channels[].repository` | 上游仓库，`owner/name` 形式。 |
| `channels[].updatedAt` | 该渠道包列表所依据的 release 中，最新的上游发布时间。 |
| `channels[].latestRelease` | 最新 release 的 tag，即使它没有贡献任何包。 |
| `channels[].releaseCount` | 上游看到的非 draft release 数。 |
| `channels[].packageCount` | 不同包 id 的数量。 |
| `channels[].versionCount` | 包版本条目数。在某个包出现在多个 release 之前，它与 `packageCount` 相等。 |
| `channels[].warningCount` | 该渠道文件 `warnings` 数组的长度。 |
| `channels[].sha256` | 渠道文件确切字节的 SHA-256，消费方可据此发现抓取被截断或损坏。 |

### `<channel>.json`

| 字段 | 含义 |
| --- | --- |
| `schemaVersion` | 整数，当前为 `1`。 |
| `channel` | 渠道名，与文件名一致。 |
| `source` | 上游 `repository`，以及 `releasesApi` 和 `releasesPage` 两个 URL。 |
| `updatedAt` | 带清单的 release 中最新的 `publishedAt`。一个都没有时为 `null`。 |
| `latestRelease` | 最新非 draft release 的 tag。`releases[0]` 是同一个 release，带细节。 |
| `releaseCount` | 上游看到的非 draft release 数。 |
| `packageCount` | `packages` 中不同包 id 的数量。 |
| `versionCount` | `packages` 的条目数。 |
| `warnings` | 生成该文件时发现的缺口，排序后的人类可读文本。为空表示没有跳过任何东西。 |
| `releases[]` | 全部非 draft release，最新在前，无论是否贡献了包。 |
| `packages[]` | 全部包版本，按 `id` 排序，同一 id 内最新版本在前。 |

`releases[]` 的条目带 `tag`、`name`、`publishedAt`、`channelUrl`、`manifestPresent`、`bundleVersion` 和 `packageCount`。`manifestPresent` 为 `false` 的 release 没有贡献任何东西，列出来只是让缺口可见。

`packages[]` 的条目带消费方下载并校验一个压缩包所需的字段：

| 字段 | 含义 |
| --- | --- |
| `id` | 包 id，例如 `wolf/g2p-multi` 或 `otter/rmvpe`。跨版本稳定。 |
| `version` | 版本串，按 release 清单的写法。 |
| `compatVersion` | 该版本保持兼容的最低版本，按清单写法。 |
| `channel` | 渠道名，条目与其他渠道合并后仍自描述。 |
| `channelUrl` | 条目来源 release 的 HTML URL。 |
| `downloadUrl` | 压缩包资产的绝对 URL。不要对它做任何解析。 |
| `sha512` | 压缩包的小写十六进制 SHA-512。 |
| `size` | 压缩包字节数。 |
| `directory` | release 给这个包的目录名。仅供参考：真正的安装目标取自压缩包内的 `desc.json`。 |
| `publishedAt` | `sourceRelease` 的发布时间。 |
| `sourceRelease` | 条目来源的 tag，原样保留。 |
| `description` | 可选。包在自己的 `desc.json` 里给自己写的一行文字，例如 `"Mandarin G2P resources."`。包没有写，或者它的声明文件读不出来时，这个键不出现。 |
| `contracts` | 可选。包实现了哪些接口，元素为 `"<interface>@<level>"` 字符串，例如 `"org.openvpi.otter.inference.F0@1"`。包没有声明任何契约时为空数组，声明读不出来时整个键不出现。 |
| `dependencies` | 可选。这个版本依赖哪些包，元素为 `{"id": ..., "version": ...}` 对象，例如 `{"id": "wolf/g2p-pinyin", "version": "1.0.0.0"}`。包不依赖任何东西、或者它的声明读不出来时，整个键不出现。 |

条目还带上游清单条目里声明的一切其他字段，原样保留、不做解释。当前是两渠道都有的 `file`（资产文件名）、wolf 的 `breaking`（布尔值）和 otter 的 `models`（内部文件名到 SHA-512 摘要的映射）。看不懂某个额外字段的消费方可以忽略它。`description`、`contracts` 和 `dependencies` 永远不在这批额外字段里：它们的形状是本索引自己的，清单里写了也会被脚本改写或丢掉，而不是原样带过来。

### `description`

`description` 是包在 `desc.json` 里给自己写的说明文字，例如 `"Mandarin G2P resources."` 或 `"Passthrough language for text that carries no linguistic content."`。消费方把它当作行内那行「摘要」显示，所以索引原样发布，只去掉首尾空白。

它是可选键，理由是两条，和 `contracts` 相同：包可能没写，声明文件也可能读不出来。这两种情况在这里没有区别，因为都没有文字可显示，所以键直接不出现，而不是给一个空字符串。`description` 本身不增加流量：它和契约出自同一份声明文件，在同一次 range 请求里读回来。

没有任何机制保证这段文字说的是这个包而不是它所属的项目，也不保证各条目之间不重复。当前就有一个渠道的包共用同一句：otter 的每个包写的都是项目的 tagline，因为它们的包声明自己没写，打包脚本补上了这句话。消费方不能把 `description` 当名字用，更不能当身份用。身份是 `id`。

### `contracts`

`contracts` 让条目能回答 release 清单回答不了的问题：托管某组接口的消费方能不能用这个版本。包把这个信息声明在压缩包里。`desc.json` 列出包的 inference 贡献，每个被指向的声明里写着它实现的 `interface` 和该接口的 `level`，例如 `org.openvpi.otter.inference.F0` 的 `1` 级。

这些声明相对旁边的模型文件很小，所以脚本用 HTTP range 请求读它们：先读一次压缩包的中央目录，再按声明各读一次。要知道一个 300 MB 包的契约，传输量是几十 KB，而不是整个压缩包。每个契约写成 `<interface>@<level>`，即消费方声明自己托管哪些契约时用的同一形式，读这个数组不需要再解释嵌套结构。`contracts` 保留为可选键，是因为这次读取可能失败。键缺失表示索引不知道这个包提供什么，这与空数组不同，脚本生成文件时会把原因作为警告打印出来。如果上游清单将来自己声明 `contracts`，就以清单为准，同样改写成字符串形式，不再读压缩包。

只有 inference 贡献会成为契约。包贡献的其他东西不在这个字段里体现。

### `dependencies`

`dependencies` 让消费方在下载之前就能查清一个版本需要什么。包在 `desc.json` 的 `dependencies` 数组里声明它依赖的其他包，每一项写一个包的 `id` 和它要求的 `version`，例如 `wolf/g2p-pinyin` 的 `1.0.0.0`。每条依赖按这个形状、按包声明的顺序原样发布。

这个数组出自回答 `contracts` 和 `description` 的同一份声明文件、同一次 range 请求，所以它本身不增加流量。两个字段都发布成字符串，因为消费方要拿要求的版本去比对它手里条目的版本串。既不写 id 也不写 version 的项会被丢掉，并打印警告。

包不声明依赖、以及它的声明读不出来，这两种情况下键都不出现，而不是发布一个空数组，因为消费方在两种情况下都没有东西可查。读取失败的原因会在生成文件时打印成警告，和处理其它缺口一样。如果上游清单将来自己声明 `dependencies`，就以清单为准，同样改写成对象形式，不再读压缩包。

## 手动同步

没有定时工作流。文件靠手工重新生成：

```bash
python3 scripts/sync.py
```

脚本读取文件顶部列出的每个渠道的全部非 draft release，抓取各自的 `manifest.json`，读每个包压缩包里的声明，重建三个 JSON 文件，并打印每渠道摘要。新增渠道就是在 `CHANNELS` 里加一项。资产主机掐断的 range 请求会先重试，之后才把包判为读不出来，因为断连接本身并不说明包有问题。

想在不写文件的前提下看仓库里的文件是否过期：

```bash
python3 scripts/sync.py --check
```

一致时退出码为 `0`，不一致为 `1`。

### 环境要求

Python 3.9 或更高，不需要第三方包。`PATH` 上有 `gh` CLI 时脚本会用它，这样能复用已有的登录和更高的限流额度。否则直接调 GitHub REST API，未认证，除非设置了 `GH_TOKEN` 或 `GITHUB_TOKEN`：

```powershell
$env:GH_TOKEN = gh auth token
python scripts/sync.py
```

对上游 API 只做读操作。脚本从不接触本仓库，所以提交和推送始终是分开的、有意的步骤。

### 确定性

输出不依赖脚本运行的时刻。没有生成时间戳，每个时间戳都从上游 release 元数据抄来，每个集合在写出前都排过序。对未变的上游状态连续运行两次，产出逐字节相同，所以 `git status` 保持干净，出现真实 diff 就意味着上游真有变化。`.gitattributes` 把行尾固定为 LF，避免 Windows 上检出时产生无谓改动。

需要知道某次同步是什么时候跑的，就用那次同步提交的提交时间。这也是文件本身不带当前时间的原因。

## 已知缺口

每渠道文件里的 `warnings` 数组是权威清单，`index.json` 按渠道暴露它的长度。数组里每一项要么是一个因缺少 `manifest.json` 资产而被跳过的 release，要么是一个同版本出现在多个 release 里的包 id。

两个渠道当前都是零告警：每个非 draft release 都带 `manifest.json`，也没有包版本重复出现。

上游的 release 清单既不声明契约、也不声明说明文字和依赖，所以每次同步都要从压缩包里读这三样。那是这份信息目前唯一存在的位置，也是 `contracts`、`description` 和 `dependencies` 都保留为可选键的原因。如果某个渠道仓库把它们补进 release 清单，脚本就能免掉这些读取，键也会变成恒有，但那是上游的改动，不是这里的。

otter 的每个包当前都写着同一句 `description`。那些包声明自己没写说明文字，otter 的打包脚本就用项目的 tagline 补上，于是 otter 条目的摘要说的是这个运行时，而不是具体哪个分析器。等这些声明各自带上自己的文字，说明就会按包区分。

有两件事这个索引有意不解决：

- **撤下的包仍会列出。** 只有当发布它的 release 被删除或改回 draft 时，条目才会消失。如果某个包只是不再包含在新 release 里，它的旧版本仍留在索引中，因为压缩包仍然可下载。只想取当前 bundle 内包的消费方，应把 `sourceRelease` 与 `latestRelease` 比对。
- **这里不比较版本。** 同一 id 内条目的顺序是最新在前，但装哪个版本由消费方决定，它可能需要的是一段 `compatVersion` 范围而不是最新版本。

## 消费方怎么用

典型做法是三件事：读 `index.json` 拿到渠道列表，抓每个渠道文件，然后按 id 选版本。

```
GET https://raw.githubusercontent.com/diffscope/synthrt-package-index/dev/index.json
GET <channels[i].url>            -> wolf.json / otter.json
```

之后按包 id 从 `packages[]` 选一个条目，下载 `downloadUrl`，并在 SHA-512 与大小和 `sha512`、`size` 不符时拒绝结果。消费方有版本要求时先按 `compatVersion` 过滤，因为某 id 的最新版本不一定兼容。装包的理由是要用某个接口实现时，按 `contracts` 过滤：没有声明这个接口的版本，装上也用不了，值得在下载之前就排除，而不是下载之后才发现。想确认一个版本需要的东西已装好或可获取时，读 `dependencies`，这样缺依赖在下载之前就能发现，而不是装完才发现。

有六个细节容易搞错：

- `downloadUrl` 已经是绝对 URL。不要拿 `file` 或它去相对抓取渠道文件的那个 URL 做解析。
- 一个 id 可能以不同版本出现多次，所以不要假设每个 id 只有一条。数组按 id 排序，同一 id 内最新在前，所以整体不是按版本排序的。
- `index.json` 里的 `ref` 指明这些文件当前发布在哪个分支。把 raw URL 作为入口，不要硬编码 `dev`，因为这个索引仍在开发中，稳定后发布分支会改成 `main`。
- `contracts` 键缺失表示索引不知道这个包提供什么，这和包什么都不提供不是一回事。需要某个接口的消费方应把缺失当成「无法确认」，绝不当成「不需要」。
- `description` 是给行显示的一行文字，不是名字，更不是身份。两个条目可能写着一模一样的文字，这个键也可能不出现，所以消费方拿 `id` 当行标题，没有摘要就显示空行，不要自己编一个。
- `dependencies` 键缺失表示包不声明依赖，或者索引读不出它的声明文件。对消费方来说这两种情况是同一件事：没有东西可查。索引不发布空数组，所以键出现时至少列着一条依赖。

### 渠道文件不是 release 清单

`<channel>.json` 的形状和 release 发布的 `manifest.json` 不同，按其中一个写的读取器读不了另一个。有两点差异要紧：

- release 清单有顶层 `bundleVersion`，因为它只描述一个 bundle。渠道文件聚合了多个 release，没有单一 bundle 版本可报：它有 `schemaVersion` 和 `latestRelease`，每个 release 的 `bundleVersion` 在 `releases[]` 里。
- release 清单用裸文件名指压缩包，指望读取器相对清单 URL 解析，这能成立是因为清单就躺在它的压缩包旁边。这里的条目跨多个 release 目录，所以每条都带自己的绝对 `downloadUrl`。

这两点差异是有意保留的。拿裸文件名去相对渠道文件自己的 URL 解析，会静默生成 `/dev/` 下必然 404 的 URL，所以期待 release 清单的读取器应该在 `bundleVersion` 上明确报错，而不是半成功。适配代码应把条目直接映射到消费方本地已有的包记录，`downloadUrl`、`sha512`、`size`、`version`、`compatVersion` 照取即可，需要知道包实现什么时再取 `contracts`，需要在界面上显示摘要时再取 `description`，需要安装前查依赖时再取 `dependencies`。
