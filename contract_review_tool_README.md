# 合同解读工具

## 启动

双击 `start_contract_review_tool.bat`，或者执行：

```bash
python C:\Users\user\Desktop\contract_review_tool.py
```

然后打开：

```text
http://127.0.0.1:8790/
```

## 功能

- 粘贴合同正文直接分析
- 上传 `txt` / `md` / `docx` / `pdf` / 图片文件
- 自动识别合同类型
- 自动抽取关键条款
- 输出风险提示和缺失项
- 保存历史记录到本地

## 代码和数据分离

建议把真实运行数据放到仓库外，例如：

```text
C:\contract-review-data
```

把 `.env.example` 复制成 `.env`，然后写入本机配置：

```text
CONTRACT_TOOL_PORT=8790
CONTRACT_TOOL_DATA_DIR=C:\contract-review-data
```

仓库里只提交代码、规则和页面，不提交合同原文、分析结果、日志和数据库。

## 说明

- 这是一个本地自用工具
- 目前是规则引擎版本，重点是可控和可复核
- PDF / 图片解析依赖可选库，未安装时会提示原因
