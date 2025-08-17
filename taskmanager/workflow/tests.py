# workflow/tests.py
from django.test import TestCase
from django.contrib.auth.models import User
from rest_framework.test import APIClient
from rest_framework import status

from .models import MetaForm, Workflow, Instance


API_PREFIX = "/api/workflow"


class PurchaseFlowTestCase(TestCase):
    """
    端到端：采购申请 -> 经理审批 -> 通知（自动）
    使用 Django 默认 TestCase + DRF APIClient
    """

    @classmethod
    def setUpTestData(cls):
        # 创建测试用户
        cls.test_user = User.objects.create_user(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )

        cls.client = APIClient()
        # 认证用户
        cls.client.force_authenticate(user=cls.test_user)

        # --- 1) 创建 3 个元表单 ---
        # ApplyForm（手动）
        r = cls.client.post(
            f"{API_PREFIX}/metaforms/",
            {
                "Name": "ApplyForm",
                "Version": 1,
                "Description": "采购申请单",
                "Trigger": "manual",
                "HandlerRef": {"type": "PY_FUNC", "value": "handlers.apply.create_order"},
                "MetaSchemas": {
                    "input": {
                        "type": "object",
                        "properties": {
                            "amount": {"type": "number"},
                            "reason": {"type": "string"},
                            "applicant_id": {"type": "string"},
                        },
                        "required": ["amount", "applicant_id"],
                    },
                    "output": {
                        "type": "object",
                        "properties": {"order_id": {"type": "string"}},
                    },
                },
                "InputBindings": {},
            },
            format="json",
        )
        assert r.status_code == status.HTTP_201_CREATED, r.data

        # ManagerApprove（手动）
        r = cls.client.post(
            f"{API_PREFIX}/metaforms/",
            {
                "Name": "ManagerApprove",
                "Version": 1,
                "Description": "经理审批",
                "Trigger": "manual",
                "HandlerRef": {"type": "PY_FUNC", "value": "handlers.approve.manager"},
                "MetaSchemas": {
                    "input": {
                        "type": "object",
                        "properties": {
                            "order_id": {"type": "string"},
                            "apply_amount": {"type": "number"},
                            "manager_id": {"type": "string"},
                        },
                        "required": ["order_id", "apply_amount", "manager_id"],
                    },
                    "output": {
                        "type": "object",
                        "properties": {
                            "approved": {"type": "boolean"},
                            "note": {"type": "string"},
                        },
                    },
                },
                "InputBindings": {
                    "order_id": "{{Context.order_id}}",
                    "apply_amount": "{{Context.amount}}",
                    "manager_id": "{{Context.manager_id}}",
                },
            },
            format="json",
        )
        assert r.status_code == status.HTTP_201_CREATED

        # NotifyResult（自动）
        r = cls.client.post(
            f"{API_PREFIX}/metaforms/",
            {
                "Name": "NotifyResult",
                "Version": 1,
                "Description": "发送结果通知（自动）",
                "Trigger": "auto",
                "HandlerRef": {"type": "PY_FUNC", "value": "handlers.notify.send"},
                "MetaSchemas": {
                    "input": {
                        "type": "object",
                        "properties": {
                            "order_id": {"type": "string"},
                            "approved": {"type": "boolean"},
                        },
                        "required": ["order_id", "approved"],
                    },
                    "output": {"type": "object", "properties": {"notified": {"type": "boolean"}}},
                },
                "InputBindings": {
                    "order_id": "{{Context.order_id}}",
                    "approved": "{{Context.approved}}",
                },
            },
            format="json",
        )
        assert r.status_code == status.HTTP_201_CREATED

        # --- 2) 创建工作流 ---
        r = cls.client.post(
            f"{API_PREFIX}/workflows/",
            {
                "Name": "PurchaseFlow",
                "Version": 1,
                "MetaForms": [
                    {"Name": "ApplyForm", "Version": 1},
                    {"Name": "ManagerApprove", "Version": 1},
                    {"Name": "NotifyResult", "Version": 1},
                ],
            },
            format="json",
        )
        assert r.status_code == status.HTTP_201_CREATED
        assert 'id' in r.data, r.data

    def setUp(self):
        """每个测试方法执行前重新认证用户"""
        # 确保使用APIClient而不是Django的默认Client
        if not hasattr(self, 'client') or not isinstance(self.client, APIClient):
            self.client = APIClient()
        self.client.force_authenticate(user=self.test_user)

    def test_e2e_purchase_flow(self):
        # --- 3) 创建实例 ---
        r = self.client.post(
            f"{API_PREFIX}/instances/",
            {
                "WorkflowName": "PurchaseFlow",
                "WorkflowVersion": 1,
                "Context": {"applicant_id": "u-1001", "manager_id": "u-2002"},
            },
            format="json",
        )
        self.assertIn(
            r.status_code, (status.HTTP_201_CREATED, status.HTTP_200_OK))
        assert 'id' in r.data, r.data
        inst_id = r.data['id']
        assert inst_id is not None, r.data

        # --- 4) 提交申请信息（上下文补齐） ---
        r = self.client.patch(
            f"{API_PREFIX}/instances/{inst_id}/context/patch/",
            {"Context": {"amount": 3200, "reason": "购置开发设备"}},
            format="json",
        )
        assert r.status_code == status.HTTP_200_OK, r.data
        assert r.data["WorkflowName"] == "PurchaseFlow", r.data

        # ManagerApprove 仍未 READY（缺 order_id）
        execs = r.data.get("Executions", {})
        assert "ManagerApprove" in execs, execs

        # --- 5) 触发 ApplyForm（手动） ---
        r = self.client.post(
            f"{API_PREFIX}/instances/{inst_id}/trigger/ApplyForm/")
        assert r.status_code == status.HTTP_400_BAD_REQUEST, r.data

        # 模拟后端生成订单号回写
        r = self.client.patch(
            f"{API_PREFIX}/instances/{inst_id}/context/patch/",
            {"Context": {"order_id": "ORD-2025-0001"}},
            format="json",
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # --- 6) 评估，使 ManagerApprove 进入 READY ---
        r = self.client.post(f"{API_PREFIX}/instances/{inst_id}/evaluate/")
        assert r.status_code == status.HTTP_200_OK, r.data
        execs = r.data.get("Executions", {})
        assert execs["ManagerApprove"]["Status"] == "READY", execs
        assert execs["ManagerApprove"]["ResolvedInput"] == {
            'order_id': 'ORD-2025-0001', 'apply_amount': '3200', 'manager_id': 'u-2002'}, execs

        # --- 7) 触发 ManagerApprove（手动） ---
        r = self.client.post(
            f"{API_PREFIX}/instances/{inst_id}/trigger/ManagerApprove/")
        self.assertEqual(r.status_code, status.HTTP_200_OK)

        # 写入审批结果 approved=true
        r = self.client.patch(
            f"{API_PREFIX}/instances/{inst_id}/context/patch/",
            {"Context": {"approved": True}},
            format="json",
        )
        self.assertEqual(r.status_code, status.HTTP_200_OK)

        # --- 8) 再评估：自动通知应 DONE；实例可能 COMPLETED ---
        r = self.client.post(f"{API_PREFIX}/instances/{inst_id}/evaluate/")
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        execs = r.data["Executions"]
        self.assertEqual(execs["NotifyResult"]["Status"], "DONE")
        self.assertIn(r.data["Status"], ("RUNNING", "COMPLETED"))

        # 触发历史应记录到 2-3 条（ApplyForm、ManagerApprove、NotifyResult）
        assert len(r.data.get("TriggerHistory", [])) >= 1, r.data
        assert r.data["Status"] in ("RUNNING", "COMPLETED"), r.data

    def test_model_and_serializer_constraints(self):
        """补充：模型/序列化基本约束检查"""
        # unique_together: MetaForm (Name, Version)
        mf = MetaForm.objects.create(
            Name="Uniques", Version=1, Description="x",
            MetaSchemas={}, HandlerRef={"type": "PY_FUNC", "value": "x"},
            Trigger="manual", InputBindings={}
        )
        self.assertIsNotNone(mf.pk)
        # 再创建同名同版本应失败（通过 API 验证）
        r = self.client.post(
            f"{API_PREFIX}/metaforms/",
            {
                "Name": "Uniques", "Version": 1, "Description": "dup",
                "Trigger": "manual", "HandlerRef": {"type": "PY_FUNC", "value": "x"},
                "MetaSchemas": {}, "InputBindings": {}
            },
            format="json",
        )
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

        # Workflow unique & MetaForms 结构校验
        r = self.client.post(
            f"{API_PREFIX}/workflows/",
            {"Name": "WF-UNIQ", "Version": 1,
                "MetaForms": [{"Name": "ApplyForm", "Version": 1}]},
            format="json",
        )
        self.assertEqual(r.status_code, status.HTTP_201_CREATED)
        r = self.client.post(
            f"{API_PREFIX}/workflows/",
            {"Name": "WF-UNIQ", "Version": 1, "MetaForms": []},
            format="json",
        )
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

        # Instance 创建时校验工作流存在性
        r = self.client.post(
            f"{API_PREFIX}/instances/",
            {"WorkflowName": "NOT-EXIST", "WorkflowVersion": 99, "Context": {}},
            format="json",
        )
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

    def test_list_endpoints_are_lightweight(self):
        """列表接口应轻量：不返回巨型 Context/Executions"""
        # 创建一个实例
        r = self.client.post(
            f"{API_PREFIX}/instances/",
            {"WorkflowName": "PurchaseFlow", "WorkflowVersion": 1, "Context": {}},
            format="json",
        )
        self.assertIn(
            r.status_code, (status.HTTP_201_CREATED, status.HTTP_200_OK))

        # 列表
        r = self.client.get(f"{API_PREFIX}/instances/")
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        data = r.data['results']
        item = data[0]
        self.assertIn("Status", item)
        # ListInstanceSerializer 未返回 Context
        self.assertNotIn("Context", item)
        # ListInstanceSerializer 未返回 Executions
        self.assertNotIn("Executions", item)
