# Scan Iteration Lab

Self-hosted photogrammetry with capture diagnostics, photo append, revision comparison and aligned model export.

面向家庭服务器的摄影测量工作台：照片 → COLMAP → OpenMVS → 纹理网格 → GLB / OBJ。

## 状态

v0.1.0 早期源码预览版。现有 Debian 13 部署已完成真实照片重建、网页操作及 Blender 导入验收；本发布目录尚未完成全新机器安装验收。单管理员、局域网 HTTP 部署，不作为公网多租户服务。

## 功能

- 网页上传照片 / ZIP，任务队列、阶段进度、日志和模型预览。
- 照片质量诊断、未注册照片、相机覆盖与启发式补拍建议。
- 原任务追加照片，保留历史轮次；新轮次重新重建，不是增量 SfM 求解器。
- 两轮共同相机配准、同步并排比较；导出同坐标系 GLB 和 OBJ / MTL / 纹理包。
- 单计算任务、最多 4 线程；CPU 工作流，不要求 CUDA。

## 边界

补拍方向来自已解算机位，不是真实表面缺失检测。模型未经标尺校准，不代表物理尺寸。反光、透明、无纹理及转盘拍摄可能失败。配准失败不会伪装为成功。

## 运行与开发

见 [安装说明](docs/INSTALL.md)、[第三方组件](THIRD_PARTY_NOTICES.md)、[发布检查](docs/RELEASE-CHECKLIST.md)。本目录不含模型工具二进制、原始照片、模型、生产数据库或服务器登录信息。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.lock
python -m pytest tests -q
```

发布候选在现有 Debian 服务器的独立目录回归：42 项通过，1 项既有 TestClient 弃用提示。使用现有 Python 环境，不表示完成全新机器安装或重新跑完整摄影测量。

## 许可

项目自有代码选择 AGPL-3.0；第三方代码保留各自许可。见 LICENSE 和 THIRD_PARTY_NOTICES.md。项目旧名称为 3D Scan Lab，应用模块名仍为 scanlab。
