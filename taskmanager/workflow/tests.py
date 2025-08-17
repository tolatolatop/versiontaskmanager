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
        assert r.status_code in (
            status.HTTP_201_CREATED, status.HTTP_200_OK), r.data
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
        assert r.status_code == status.HTTP_200_OK, r.data

        # 写入审批结果 approved=true
        r = self.client.patch(
            f"{API_PREFIX}/instances/{inst_id}/context/patch/",
            {"Context": {"approved": True}},
            format="json",
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # --- 8) 再评估：自动通知应 DONE；实例可能 COMPLETED ---
        r = self.client.post(f"{API_PREFIX}/instances/{inst_id}/evaluate/")
        assert r.status_code == status.HTTP_200_OK, r.data
        execs = r.data["Executions"]
        assert execs["NotifyResult"]["Status"] == "DONE", execs
        assert r.data["Status"] in ("RUNNING", "COMPLETED"), r.data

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
        assert mf.pk is not None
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
        assert r.status_code == status.HTTP_400_BAD_REQUEST, r.data

        # Workflow unique & MetaForms 结构校验
        r = self.client.post(
            f"{API_PREFIX}/workflows/",
            {"Name": "WF-UNIQ", "Version": 1,
                "MetaForms": [{"Name": "ApplyForm", "Version": 1}]},
            format="json",
        )
        assert r.status_code == status.HTTP_201_CREATED, r.data
        r = self.client.post(
            f"{API_PREFIX}/workflows/",
            {"Name": "WF-UNIQ", "Version": 1, "MetaForms": []},
            format="json",
        )
        assert r.status_code == status.HTTP_400_BAD_REQUEST, r.data

        # Instance 创建时校验工作流存在性
        r = self.client.post(
            f"{API_PREFIX}/instances/",
            {"WorkflowName": "NOT-EXIST", "WorkflowVersion": 99, "Context": {}},
            format="json",
        )
        assert r.status_code == status.HTTP_400_BAD_REQUEST, r.data

    def test_list_endpoints_are_lightweight(self):
        """列表接口应轻量：不返回巨型 Context/Executions"""
        # 创建一个实例
        r = self.client.post(
            f"{API_PREFIX}/instances/",
            {"WorkflowName": "PurchaseFlow", "WorkflowVersion": 1, "Context": {}},
            format="json",
        )
        assert r.status_code in (
            status.HTTP_201_CREATED, status.HTTP_200_OK), r.data

        # 列表
        r = self.client.get(f"{API_PREFIX}/instances/")
        assert r.status_code == status.HTTP_200_OK, r.data
        data = r.data['results']
        item = data[0]
        assert "Status" in item, item
        # ListInstanceSerializer 未返回 Context
        assert "Context" not in item, item
        # ListInstanceSerializer 未返回 Executions
        assert "Executions" not in item, item

        # 检查所有列表项都包含id字段
        for item in data:
            assert "id" in item, f"列表项缺少id字段: {item}"
            assert item["id"] is not None, f"列表项id为空: {item}"

        # 检查其他必要字段
        for item in data:
            assert "WorkflowName" in item, f"列表项缺少WorkflowName字段: {item}"
            assert "WorkflowVersion" in item, f"列表项缺少WorkflowVersion字段: {item}"
            assert "Status" in item, f"列表项缺少Status字段: {item}"
            assert "created_at" in item, f"列表项缺少created_at字段: {item}"
            assert "updated_at" in item, f"列表项缺少updated_at字段: {item}"

    def test_all_list_endpoints_return_id_fields(self):
        """检查所有列表接口都返回包含id字段的数据"""

        # 测试 MetaForms 列表接口
        r = self.client.get(f"{API_PREFIX}/metaforms/")
        assert r.status_code == status.HTTP_200_OK, r.data
        data = r.data['results']
        for item in data:
            assert "id" in item, f"MetaForm列表项缺少id字段: {item}"
            assert item["id"] is not None, f"MetaForm列表项id为空: {item}"
            # 检查其他必要字段
            assert "Name" in item, f"MetaForm列表项缺少Name字段: {item}"
            assert "Version" in item, f"MetaForm列表项缺少Version字段: {item}"
            assert "Trigger" in item, f"MetaForm列表项缺少Trigger字段: {item}"

        # 测试 Workflows 列表接口
        r = self.client.get(f"{API_PREFIX}/workflows/")
        assert r.status_code == status.HTTP_200_OK, r.data
        data = r.data['results']
        for item in data:
            assert "id" in item, f"Workflow列表项缺少id字段: {item}"
            assert item["id"] is not None, f"Workflow列表项id为空: {item}"
            # 检查其他必要字段
            assert "Name" in item, f"Workflow列表项缺少Name字段: {item}"
            assert "Version" in item, f"Workflow列表项缺少Version字段: {item}"
            assert "MetaFormsCount" in item, f"Workflow列表项缺少MetaFormsCount字段: {item}"

        # 测试 Instances 列表接口
        r = self.client.get(f"{API_PREFIX}/instances/")
        assert r.status_code == status.HTTP_200_OK, r.data
        data = r.data['results']
        for item in data:
            assert "id" in item, f"Instance列表项缺少id字段: {item}"
            assert item["id"] is not None, f"Instance列表项id为空: {item}"
            # 检查其他必要字段
            assert "WorkflowName" in item, f"Instance列表项缺少WorkflowName字段: {item}"
            assert "WorkflowVersion" in item, f"Instance列表项缺少WorkflowVersion字段: {item}"
            assert "Status" in item, f"Instance列表项缺少Status字段: {item}"

    def test_get_metaform_by_name_version(self):
        """测试通过Name和Version获取MetaForm详情的接口"""

        # 测试成功获取存在的MetaForm
        r = self.client.get(
            f"{API_PREFIX}/metaforms/by-name-version/?name=ApplyForm&version=1")
        assert r.status_code == status.HTTP_200_OK, r.data

        # 验证返回的数据结构
        data = r.data
        assert data["Name"] == "ApplyForm", f"返回的Name不正确: {data}"
        assert data["Version"] == 1, f"返回的Version不正确: {data}"
        assert "MetaSchemas" in data, f"返回数据缺少MetaSchemas字段: {data}"
        assert "HandlerRef" in data, f"返回数据缺少HandlerRef字段: {data}"
        assert "Trigger" in data, f"返回数据缺少Trigger字段: {data}"
        assert "InputBindings" in data, f"返回数据缺少InputBindings字段: {data}"
        assert "Description" in data, f"返回数据缺少Description字段: {data}"
        assert "created_at" in data, f"返回数据缺少created_at字段: {data}"
        assert "updated_at" in data, f"返回数据缺少updated_at字段: {data}"

        # 测试获取另一个存在的MetaForm
        r = self.client.get(
            f"{API_PREFIX}/metaforms/by-name-version/?name=ManagerApprove&version=1")
        assert r.status_code == status.HTTP_200_OK, r.data
        assert r.data["Name"] == "ManagerApprove", f"返回的Name不正确: {r.data}"
        assert r.data["Version"] == 1, f"返回的Version不正确: {r.data}"

        # 测试获取自动触发的MetaForm
        r = self.client.get(
            f"{API_PREFIX}/metaforms/by-name-version/?name=NotifyResult&version=1")
        assert r.status_code == status.HTTP_200_OK, r.data
        assert r.data["Name"] == "NotifyResult", f"返回的Name不正确: {r.data}"
        assert r.data["Trigger"] == "auto", f"返回的Trigger不正确: {r.data}"

        # 测试缺少name参数
        r = self.client.get(
            f"{API_PREFIX}/metaforms/by-name-version/?version=1")
        assert r.status_code == status.HTTP_400_BAD_REQUEST, r.data
        assert "name" in r.data["detail"], f"错误信息应该提到name参数: {r.data}"

        # 测试缺少version参数
        r = self.client.get(
            f"{API_PREFIX}/metaforms/by-name-version/?name=ApplyForm")
        assert r.status_code == status.HTTP_400_BAD_REQUEST, r.data
        assert "version" in r.data["detail"], f"错误信息应该提到version参数: {r.data}"

        # 测试version参数不是有效整数
        r = self.client.get(
            f"{API_PREFIX}/metaforms/by-name-version/?name=ApplyForm&version=abc")
        assert r.status_code == status.HTTP_400_BAD_REQUEST, r.data
        assert "version" in r.data["detail"], f"错误信息应该提到version参数: {r.data}"

        # 测试获取不存在的MetaForm
        r = self.client.get(
            f"{API_PREFIX}/metaforms/by-name-version/?name=NotExist&version=999")
        assert r.status_code == status.HTTP_404_NOT_FOUND, r.data
        assert "未找到" in r.data["detail"], f"错误信息应该提到未找到: {r.data}"

        # 测试获取不存在的版本
        r = self.client.get(
            f"{API_PREFIX}/metaforms/by-name-version/?name=ApplyForm&version=999")
        assert r.status_code == status.HTTP_404_NOT_FOUND, r.data
        assert "未找到" in r.data["detail"], r.data

    def test_trigger_with_form_data(self):
        """测试分离后的表单数据提交和触发接口"""

        # 创建一个实例
        r = self.client.post(
            f"{API_PREFIX}/instances/",
            {"WorkflowName": "PurchaseFlow", "WorkflowVersion": 1, "Context": {}},
            format="json",
        )
        assert r.status_code in (
            status.HTTP_201_CREATED, status.HTTP_200_OK), r.data
        inst_id = r.data['id']

        # 提交申请信息（上下文补齐）
        r = self.client.patch(
            f"{API_PREFIX}/instances/{inst_id}/context/patch/",
            {"Context": {"amount": 3200, "reason": "购置开发设备"}},
            format="json",
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # 模拟后端生成订单号回写
        r = self.client.patch(
            f"{API_PREFIX}/instances/{inst_id}/context/patch/",
            {"Context": {"order_id": "ORD-2025-0001"}},
            format="json",
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # 评估，使 ApplyForm 进入 READY
        r = self.client.post(f"{API_PREFIX}/instances/{inst_id}/evaluate/")
        assert r.status_code == status.HTTP_200_OK, r.data

        # 测试1: 使用新的submit-form-data接口提交表单数据
        form_data = {
            "amount": 5000,
            "reason": "升级开发环境",
            "applicant_id": "u-1001"
        }
        r = self.client.post(
            f"{API_PREFIX}/instances/{inst_id}/submit-form-data/ApplyForm/",
            {"form_data": form_data},
            format="json"
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # 验证表单数据已写入Context
        context = r.data["Context"]
        assert context["ApplyForm.input.amount"] == 5000, f"Context中缺少表单数据: {context}"
        assert context["ApplyForm.input.reason"] == "升级开发环境", f"Context中缺少表单数据: {context}"
        assert context[
            "ApplyForm.input.applicant_id"] == "u-1001", f"Context中缺少表单数据: {context}"

        # 验证状态已更新（重新评估后）
        executions = r.data["Executions"]
        assert "ApplyForm" in executions, "应该有ApplyForm的执行状态"

        # 先评估实例状态，确保状态是最新的
        r = self.client.post(f"{API_PREFIX}/instances/{inst_id}/evaluate/")
        assert r.status_code == status.HTTP_200_OK, r.data

        # 再次获取实例状态
        r = self.client.get(f"{API_PREFIX}/instances/{inst_id}/")
        assert r.status_code == status.HTTP_200_OK, r.data

        executions = r.data["Executions"]
        assert "ApplyForm" in executions, f"应该有ApplyForm的执行状态: {executions}"
        assert "Status" in executions[
            "ApplyForm"], f"ApplyForm应该有Status字段: {executions['ApplyForm']}"
        assert executions["ApplyForm"][
            "Status"] == "READY", f"ApplyForm状态不正确: {executions} {r.data['Context']}"

        # 测试2: 提交缺少必填字段的数据（应该失败）
        invalid_form_data = {
            "amount": 5000
            # 缺少 reason 和 applicant_id
        }
        r = self.client.post(
            f"{API_PREFIX}/instances/{inst_id}/submit-form-data/ApplyForm/",
            {"form_data": invalid_form_data},
            format="json"
        )
        assert r.status_code == status.HTTP_400_BAD_REQUEST, r.data
        assert "表单数据校验失败" in r.data["detail"], f"应该提示校验失败: {r.data}"

        # 测试3: 提交空表单数据（应该成功）
        r = self.client.post(
            f"{API_PREFIX}/instances/{inst_id}/submit-form-data/ApplyForm/",
            {"form_data": {}},
            format="json"
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # 测试4: 提交无效类型的表单数据（应该失败）
        invalid_type_data = {
            "amount": "不是数字",  # 应该是number类型
            "reason": "测试原因",
            "applicant_id": "u-1001"
        }
        r = self.client.post(
            f"{API_PREFIX}/instances/{inst_id}/submit-form-data/ApplyForm/",
            {"form_data": invalid_type_data},
            format="json"
        )
        assert r.status_code == status.HTTP_400_BAD_REQUEST, r.data
        assert "表单数据校验失败" in r.data["detail"], f"应该提示校验失败: {r.data}"

        # 测试5: 使用trigger接口触发执行（不传入表单数据）
        r = self.client.post(
            f"{API_PREFIX}/instances/{inst_id}/trigger/ApplyForm/"
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # 验证触发历史记录了执行信息
        trigger_history = r.data["TriggerHistory"]
        assert len(trigger_history) > 0, "应该有触发历史记录"
        last_trigger = trigger_history[-1]
        assert last_trigger["FormName"] == "ApplyForm", f"触发历史记录不正确: {last_trigger}"
        assert "Output" in last_trigger, f"触发历史应该包含Output: {last_trigger}"

        # 测试6: 验证多次提交表单数据都能成功
        # 先评估实例状态
        r = self.client.post(f"{API_PREFIX}/instances/{inst_id}/evaluate/")
        assert r.status_code == status.HTTP_200_OK, r.data

        # 再次提交表单数据（应该成功）
        new_form_data = {"amount": 3000,
                         "reason": "测试多次提交", "applicant_id": "u-1001"}
        r = self.client.post(
            f"{API_PREFIX}/instances/{inst_id}/submit-form-data/ApplyForm/",
            {"form_data": new_form_data},
            format="json"
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # 验证新的表单数据已写入Context
        context = r.data["Context"]
        assert context["ApplyForm.input.amount"] == 3000, f"Context中应该包含新的表单数据: {context}"
        assert context[
            "ApplyForm.input.reason"] == "测试多次提交", f"Context中应该包含新的表单数据: {context}"

        # 测试7: 验证trigger接口的职责单一性（只负责触发，不处理表单数据）
        r = self.client.post(
            f"{API_PREFIX}/instances/{inst_id}/trigger/ApplyForm/"
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # 验证trigger接口没有改变表单数据
        context = r.data["Context"]
        assert context["ApplyForm.input.amount"] == 3000, f"trigger接口不应该改变表单数据: {context}"
        assert context[
            "ApplyForm.input.reason"] == "测试多次提交", f"trigger接口不应该改变表单数据: {context}"

    def test_get_form_input_output(self):
        """测试获取表单解析后的input和output值"""

        # 创建一个实例
        r = self.client.post(
            f"{API_PREFIX}/instances/",
            {"WorkflowName": "PurchaseFlow", "WorkflowVersion": 1,
                "Context": {"manager_id": "u-2002"}},
            format="json",
        )
        assert r.status_code in (
            status.HTTP_201_CREATED, status.HTTP_200_OK), r.data
        inst_id = r.data['id']

        # 提交申请信息（上下文补齐）
        r = self.client.patch(
            f"{API_PREFIX}/instances/{inst_id}/context/patch/",
            {"Context": {"amount": 3200, "reason": "购置开发设备"}},
            format="json",
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # 模拟后端生成订单号回写
        r = self.client.patch(
            f"{API_PREFIX}/instances/{inst_id}/context/patch/",
            {"Context": {"order_id": "ORD-2025-0001"}},
            format="json",
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # 先使用submit-form-data接口为ApplyForm输入值
        form_data = {
            "amount": 3200,
            "reason": "购置开发设备",
            "applicant_id": "u-1001"
        }
        r = self.client.post(
            f"{API_PREFIX}/instances/{inst_id}/submit-form-data/ApplyForm/",
            {"form_data": form_data},
            format="json"
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # 测试1: 获取ApplyForm的input值（应该包含用户输入的数据）
        r = self.client.get(
            f"{API_PREFIX}/instances/{inst_id}/form/ApplyForm/input/")
        assert r.status_code == status.HTTP_200_OK, r.data

        data = r.data
        assert data["form_name"] == "ApplyForm", f"返回的表单名称不正确: {data}"
        assert "resolved_input" in data, f"应该包含resolved_input字段: {data}"
        assert "input_schema" in data, f"应该包含input_schema字段: {data}"
        assert "input_bindings" in data, f"应该包含input_bindings字段: {data}"

        # 验证用户输入的数据
        resolved_input = data["resolved_input"]
        assert resolved_input["amount"] == 3200, f"amount字段解析不正确: {resolved_input}"
        assert resolved_input["reason"] == "购置开发设备", f"reason字段解析不正确: {resolved_input}"
        assert resolved_input[
            "applicant_id"] == "u-1001", f"applicant_id字段解析不正确: {resolved_input}"

        # 测试2: 获取ManagerApprove的input值（应该包含模板解析的数据）
        r = self.client.get(
            f"{API_PREFIX}/instances/{inst_id}/form/ManagerApprove/input/")
        assert r.status_code == status.HTTP_200_OK, r.data

        data = r.data
        resolved_input = data["resolved_input"]
        assert resolved_input[
            "order_id"] == "ORD-2025-0001", f"order_id字段解析不正确: {resolved_input}"
        assert resolved_input[
            "apply_amount"] == '3200', f"apply_amount字段解析不正确: {resolved_input}"
        assert resolved_input[
            "manager_id"] == "u-2002", f"manager_id字段解析不正确: {resolved_input}"

        # 测试3: 更新表单数据后，获取input值应该包含新的用户输入
        updated_form_data = {
            "amount": 5000,
            "reason": "升级开发环境",
            "applicant_id": "u-1001"
        }
        r = self.client.post(
            f"{API_PREFIX}/instances/{inst_id}/submit-form-data/ApplyForm/",
            {"form_data": updated_form_data},
            format="json"
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # 再次获取ApplyForm的input值，应该包含更新后的用户输入数据
        r = self.client.get(
            f"{API_PREFIX}/instances/{inst_id}/form/ApplyForm/input/")
        assert r.status_code == status.HTTP_200_OK, r.data

        resolved_input = r.data["resolved_input"]
        assert resolved_input["amount"] == 5000, f"更新后的amount应该正确: {resolved_input}"
        assert resolved_input["reason"] == "升级开发环境", f"更新后的reason应该正确: {resolved_input}"
        assert resolved_input[
            "applicant_id"] == "u-1001", f"更新后的applicant_id应该正确: {resolved_input}"

        # 测试4: 获取不存在的表单（应该失败）
        r = self.client.get(
            f"{API_PREFIX}/instances/{inst_id}/form/NotExistForm/input/")
        assert r.status_code == status.HTTP_404_NOT_FOUND, r.data

        # 测试5: 触发ApplyForm执行后，获取output值
        # 先评估实例状态，确保ApplyForm进入READY状态
        r = self.client.post(f"{API_PREFIX}/instances/{inst_id}/evaluate/")
        assert r.status_code == status.HTTP_200_OK, r.data

        # 验证ApplyForm状态
        executions = r.data["Executions"]
        assert "ApplyForm" in executions, f"应该有ApplyForm的执行状态: {executions}"
        assert executions["ApplyForm"][
            "Status"] == "READY", f"ApplyForm应该处于READY状态: {executions}"

        # 现在触发ApplyForm
        r = self.client.post(
            f"{API_PREFIX}/instances/{inst_id}/trigger/ApplyForm/")
        assert r.status_code == status.HTTP_200_OK, r.data

        # 假设后台更新order_id到context中
        r = self.client.patch(
            f"{API_PREFIX}/instances/{inst_id}/context/patch/",
            {"Context": {"ApplyForm.output.order_id": "ORD-2025-0002"}},
            format="json",
        )
        assert r.status_code == status.HTTP_200_OK, r.data

        # 获取ApplyForm的output值
        r = self.client.get(
            f"{API_PREFIX}/instances/{inst_id}/form/ApplyForm/output/")
        assert r.status_code == status.HTTP_200_OK, r.data

        data = r.data
        assert data["form_name"] == "ApplyForm", f"返回的表单名称不正确: {data}"
        assert "resolved_output" in data, f"应该包含resolved_output字段: {data}"
        assert "output_schema" in data, f"应该包含output_schema字段: {data}"
        assert "execution_status" in data, f"应该包含execution_status字段: {data}"

        # 验证output数据
        resolved_output = data["resolved_output"]
        assert data["execution_status"] == "DONE", f"执行状态应该是DONE: {data}"

        # 测试6: 获取未执行表单的output值（应该为空）
        r = self.client.get(
            f"{API_PREFIX}/instances/{inst_id}/form/ManagerApprove/output/")
        assert r.status_code == status.HTTP_200_OK, r.data

        data = r.data
        resolved_output = data["resolved_output"]
        # ManagerApprove还没有执行，output应该为空或None
        assert not resolved_output or all(
            v is None for v in resolved_output.values()), f"未执行表单的output应该为空: {resolved_output}"
