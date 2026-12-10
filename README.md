# 两个 Python 后端怎样通过同一个网关协作

用户发起一次工作流。应用 B 的后端请求应用 A 提供的“生成校验文件”动作，A 的后端从文件服务读取样本、计算 SHA-256，再请求文件服务写入结果。B 将 A 的结果或权限错误原样返回。这个例子用于讨论 TOS 应用代理与跨应用调用的区别。

## 运行

在 macOS 或 Linux 上使用 Python 3.10 或更新版本，无需安装依赖。

```sh
python3 demo.py
```

脚本启动一个回环 HTTP 网关和两个独立的 Python 应用进程。网关通过各自的 Unix socket 把请求交给 B 或 A。脚本自动执行两次、验证调用顺序和文件内容，随后关闭服务并清理样本。

```text
reader: B -> gateway -> A -> files (read, write): 403 read-only user
editor: B -> gateway -> A -> files (read, write): 200 example.sha256
```

## 一次请求经过哪里

| 请求方 | 网关入口 | 执行方 |
| --- | --- | --- |
| 用户客户端 | `POST /v2/proxy/demo-workflow/run` | B 后端编排工作流 |
| B 后端 | `POST /v2/proxy/demo-digest/create` | A 后端执行已开放的动作 |
| A 后端 | `POST /demo-files/read` | 文件服务读取 example.txt |
| A 后端 | `POST /demo-files/write` | 文件服务按发起用户的权限决定是否写入 example.sha256 |

网关显式允许 B 调用 A 的这个动作。每一跳携带同一个临时用户会话，下游服务按该用户自己的文件权限处理请求。用户身份和应用身份分别校验。示例用随机生成的 `X-Demo-Session` 和 `X-Demo-App` 表示这两个身份。

## 和 TOS 文档的关系

TOS 开发指南为应用前端访问本应用后端定义了 `/v2/proxy/<app_id>/<api_name>`，文件 API 文档另行定义了文件操作及用户会话、CSRF 要求。这里复用应用代理的路径形式；网关、服务调用授权、两个示例身份和文件服务均为本地实现。以上运行结果证明后端协作及文件授权的示例行为。真实 TOS 是否接受 B 后端作为 A 的调用方，需要独立的设备证据；上架支持范围由平台说明。[官方前后端请求规范](https://help.terra-master.com/cn/developer/development-docs/deb-development-specification/frontend-backend-request) · [官方文件 API](https://help.terra-master.com/cn/developer/api/details)
