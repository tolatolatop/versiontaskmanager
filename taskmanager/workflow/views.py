from typing import Any, Dict, List, Tuple, Optional
import re

from django.db import transaction
from django.utils import timezone

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from jsonschema import validate, ValidationError

from .models import MetaForm, Workflow, Instance
from .serializers import (
    CreateMetaFormSerializer,
    ListMetaFormSerializer,
    DetailMetaFormSerializer,
    CreateWorkflowSerializer,
    ListWorkflowSerializer,
    DetailWorkflowSerializer,
    CreateInstanceSerializer,
    ListInstanceSerializer,
    DetailInstanceSerializer,
    PatchInstanceContextSerializer,
    FormInputResponseSerializer,
    FormOutputResponseSerializer,
)

# =========================================================
# 小工具：模板解析 & 必填字段校验（极简，无外部依赖）
# 支持 {{Context.xxx}} 或 {{xxx}} 两种；xxx 可为 a.b.c 点号路径。
# =========================================================

VAR_PATTERN = re.compile(r"\{\{\s*([^\}]+?)\s*\}\}")


def _get_by_path(data: Any, path: str) -> Any:
    """从 dict 中通过 'a.b.c' 路径取值，不存在抛 KeyError。"""
    cur = data
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise KeyError(path)
    return cur


def render_template_string(template: Any, ctx: Dict[str, Any]) -> Any:
    """
    若为字符串，替换其中的 {{ ... }} 变量；
    若为非字符串，原样返回（便于支持字面量）。
    """
    if not isinstance(template, str):
        return template

    def repl(m):
        expr = m.group(1).strip()
        # 支持 {{Context.x}} / {{x}} 两种写法；默认从 Context 顶层查
        if expr.startswith("Context."):
            expr = expr[len("Context."):]
        try:
            return str(_get_by_path(ctx, expr))
        except KeyError:
            # 未解析成功，抛异常让上层判断“不满足”
            raise

    try:
        return VAR_PATTERN.sub(repl, template)
    except KeyError as e:
        # 上层据此判定“尚未就绪”
        raise


def _required_ok(schema: Dict[str, Any], data: Dict[str, Any]) -> bool:
    """只做最小校验：required 字段必须存在且非 None。"""
    if not isinstance(schema, dict):
        return True
    required = schema.get("required") or []
    if not isinstance(required, list):
        return True
    for k in required:
        if k not in data:
            return False
        if data[k] is None:
            return False
    return True


# =========================================================
# 调度：根据 Workflow.MetaForms + MetaForm.InputBindings
# 推导每个表单的 ResolvedInput -> READY/RUNNING/DONE
# =========================================================

def evaluate_instance(instance: Instance) -> Instance:
    """
    根据当前 Instance.Context 推导 Executions：
    - 渲染每个 MetaForm 的 InputBindings 到 ResolvedInput
    - 校验 required，若通过：
        - Trigger=auto 且尚未执行/运行中 -> 标记 RUNNING 并“假执行”完成（示例）
        - Trigger=manual -> 标记 READY
    - 若已 DONE/RUNNING 则不重复处理
    注意：此处为演示，把 auto 任务直接“秒完成”；你可改为入队异步任务。
    """
    wf = instance.get_workflow()
    executions = dict(instance.Executions or {})
    ctx = dict(instance.Context or {})

    for mf_ref in (wf.MetaForms or []):
        name = mf_ref.get("Name")
        ver = mf_ref.get("Version")
        try:
            mf = MetaForm.objects.get(Name=name, Version=ver)
        except MetaForm.DoesNotExist:
            # 引用缺失，跳过或记录错误
            continue

        # 若已 DONE 或 RUNNING，跳过（避免重复）
        ex = executions.get(name, {})
        status_now = ex.get("Status")
        if status_now in ("DONE", "RUNNING"):
            continue

        # 解析绑定
        resolved_input: Dict[str, Any] = {}
        bindings: Dict[str, Any] = mf.InputBindings or {}
        bindings_ok = True

        # 优先级解析：form.input.field > {{Context.xxx}} > 未就绪
        for field, tmpl in bindings.items():
            # 第一优先级：检查是否有用户输入的表单数据
            form_input_key = f"{name}.input.{field}"
            if form_input_key in ctx:
                resolved_input[field] = ctx[form_input_key]
                continue

            # 第二优先级：模板解析 {{Context.xxx}}
            try:
                resolved_input[field] = render_template_string(tmpl, ctx)
            except KeyError:
                # 模板解析失败，标记为未就绪
                bindings_ok = False
                break

        # 若绑定未能解析完全，看看是否本身就是"无需绑定的纯手填场景"
        # 允许 InputBindings 为空；此时若 schema.required 为空，也可进入 READY（manual）或 RUNNING（auto）
        input_schema = (mf.MetaSchemas or {}).get("input") or {}

        # 特殊处理：如果InputBindings为空，检查用户是否通过submit-form-data提供了required字段
        if not bindings and input_schema:
            required_fields = input_schema.get("required", [])
            if required_fields:
                # 检查用户是否提供了所有required字段
                for field in required_fields:
                    form_input_key = f"{name}.input.{field}"
                    if form_input_key in ctx:
                        resolved_input[field] = ctx[form_input_key]
                    else:
                        # 缺少required字段，标记为未就绪
                        bindings_ok = False
                        break
                # 如果所有required字段都有，标记为就绪
                if bindings_ok:
                    ex = executions.get(name, {})
                    ex["ResolvedInput"] = resolved_input
                    ex["Trigger"] = mf.Trigger
                    ex["Status"] = "READY"
                    executions[name] = ex
                    continue

        # required 校验（最小校验）
        if bindings_ok and _required_ok(input_schema, resolved_input):
            # 满足执行条件
            ex = executions.get(name, {})
            ex["ResolvedInput"] = resolved_input
            ex["Trigger"] = mf.Trigger

            if mf.Trigger == "auto":
                # 示例：直接"假执行"写回 Output 并 DONE（生产中应改为异步分发）
                ex["Status"] = "RUNNING"
                executions[name] = ex
                # 假执行输出：把输入复制到输出；可替换为真实 Handler 执行
                output = {"echo": resolved_input,
                          "finished_at": timezone.now().isoformat()}
                ex["Output"] = output
                ex["Status"] = "DONE"
                # 将结果提升到 Context（简单策略：merge 至顶层；冲突按新值覆盖）
                if isinstance(output, dict):
                    ctx.update(output)
                # 记录历史
                hist = list(instance.TriggerHistory or [])
                hist.append({
                    "FormName": name,
                    "Input": resolved_input,
                    "Output": output,
                    "Status": "DONE",
                    "At": timezone.now().isoformat()
                })
                instance.TriggerHistory = hist
            else:
                # manual -> READY
                ex["Status"] = "READY"
                executions[name] = ex
        else:
            # 未就绪：如果之前是 READY（但依赖反而不满足），可回退为"未就绪"
            # 为避免闪烁，这里选择"不覆盖"；你可按需回退。
            ex = executions.get(name, {})
            ex["Status"] = "PENDING"  # 明确设置状态为PENDING
            ex["Trigger"] = mf.Trigger  # 设置触发方式
            executions[name] = ex

    instance.Executions = executions
    instance.Context = ctx
    # 若所有条目 DONE 或空，则可考虑更新整体状态为 COMPLETED
    if executions and all(v.get("Status") == "DONE" for v in executions.values()):
        instance.Status = "COMPLETED"
    else:
        instance.Status = instance.Status or "RUNNING"
    instance.save(update_fields=["Executions",
                  "Context", "Status", "updated_at"])
    return instance


# =========================================================
# MetaForm
# =========================================================

class MetaFormViewSet(viewsets.ModelViewSet):
    queryset = MetaForm.objects.all().order_by("-updated_at", "-id")

    def get_serializer_class(self):
        if self.action == "list":
            return ListMetaFormSerializer
        if self.action == "retrieve":
            return DetailMetaFormSerializer
        # create/update/partial_update
        return CreateMetaFormSerializer

    # GET /metaforms/by-name-version/?name=ApplyForm&version=1
    @action(detail=False, methods=["get"], url_path="by-name-version")
    def by_name_version(self, request):
        """通过Name和Version获取MetaForm详情"""
        name = request.query_params.get("name")
        version = request.query_params.get("version")

        if not name or not version:
            return Response(
                {"detail": "必须提供name和version查询参数"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            version_int = int(version)
        except ValueError:
            return Response(
                {"detail": "version必须是有效的整数"},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            metaform = MetaForm.objects.get(Name=name, Version=version_int)
            serializer = DetailMetaFormSerializer(metaform)
            return Response(serializer.data)
        except MetaForm.DoesNotExist:
            return Response(
                {"detail": f"未找到Name={name}, Version={version}的MetaForm"},
                status=status.HTTP_404_NOT_FOUND
            )


# =========================================================
# Workflow
# =========================================================

class WorkflowViewSet(viewsets.ModelViewSet):
    queryset = Workflow.objects.all().order_by("-updated_at", "-id")

    def get_serializer_class(self):
        if self.action == "list":
            return ListWorkflowSerializer
        if self.action == "retrieve":
            return DetailWorkflowSerializer
        return CreateWorkflowSerializer


# =========================================================
# Instance
# =========================================================

class InstanceViewSet(viewsets.ModelViewSet):
    queryset = Instance.objects.all().order_by("-updated_at", "-id")

    def get_object(self) -> Instance:
        return super().get_object()

    def get_serializer_class(self):
        if self.action == "list":
            return ListInstanceSerializer
        if self.action in ("retrieve", "create"):
            return DetailInstanceSerializer
        if self.action == "get_form_input":
            return FormInputResponseSerializer
        if self.action == "get_form_output":
            return FormOutputResponseSerializer
        # 默认用详情序列化
        return DetailInstanceSerializer

    @transaction.atomic
    def perform_create(self, serializer):
        instance = serializer.save()
        # 创建后立即做一次自动评估（便于首个 READY/auto 任务就绪）
        evaluate_instance(instance)
        # 使用CreateInstanceSerializer创建，但返回DetailInstanceSerializer的结果
        return Response(DetailInstanceSerializer(instance).data, status=status.HTTP_201_CREATED)

    # PATCH /instances/{id}/context/patch
    @action(detail=True, methods=["patch"], url_path="context/patch")
    def context_patch(self, request, pk=None):
        instance = self.get_object()
        serializer = PatchInstanceContextSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.update(instance, serializer.validated_data)
        # 更新后做一次评估
        evaluate_instance(instance)
        return Response(DetailInstanceSerializer(instance).data, status=status.HTTP_200_OK)

    # POST /instances/{id}/evaluate
    @action(detail=True, methods=["post"], url_path="evaluate")
    def evaluate(self, request, pk=None):
        instance = self.get_object()
        evaluate_instance(instance)
        return Response(DetailInstanceSerializer(instance).data, status=status.HTTP_200_OK)

    # POST /instances/{id}/submit-form-data/{form_name}
    @action(detail=True, methods=["post"], url_path=r"submit-form-data/(?P<form_name>[^/]+)")
    def submit_form_data(self, request, pk=None, form_name: str = ""):
        """
        提交表单数据但不触发执行：
        - 校验表单数据格式
        - 将数据写入Context（使用FormName.input.field_name作为key）
        - 重新评估实例状态
        - 不执行表单逻辑，仅更新数据
        """
        instance = self.get_object()

        # 获取表单定义
        try:
            workflow = instance.get_workflow()
            metaform = None
            for mf_ref in workflow.MetaForms or []:
                if mf_ref.get("Name") == form_name:
                    metaform = MetaForm.objects.get(
                        Name=mf_ref["Name"],
                        Version=mf_ref["Version"]
                    )
                    break

            if not metaform:
                return Response(
                    {"detail": f"未找到表单定义: {form_name}"},
                    status=status.HTTP_404_NOT_FOUND
                )
        except Exception as e:
            return Response(
                {"detail": f"获取表单定义失败: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        # 校验传入的表单数据
        form_data = request.data.get("form_data", {})
        if form_data:
            input_schema = metaform.MetaSchemas.get("input", {})
            if input_schema:
                try:
                    validate(instance=form_data, schema=input_schema)
                except ValidationError as e:
                    return Response(
                        {"detail": f"表单数据校验失败: {str(e)}"},
                        status=status.HTTP_400_BAD_REQUEST
                    )

        # 将表单数据写入Context，使用FormName.input.field_name作为key
        ctx = dict(instance.Context or {})
        if form_data:
            for field_name, field_value in form_data.items():
                ctx_key = f"{form_name}.input.{field_name}"
                ctx[ctx_key] = field_value
            instance.Context = ctx
            instance.save(update_fields=["Context", "updated_at"])

        # 重新评估实例状态（因为Context已更新）
        evaluate_instance(instance)
        instance.refresh_from_db()

        # 返回更新后的实例状态
        return Response(DetailInstanceSerializer(instance).data, status=status.HTTP_200_OK)

    # GET /instances/{id}/form/{form_name}/input
    @action(detail=True, methods=["get"], url_path=r"form/(?P<form_name>[^/]+)/input", name="get_form_input")
    def get_form_input(self, request, pk=None, form_name: str = ""):
        """
        获取表单的解析后input值：
        - 优先从Context中获取form_name.input.field_name
        - 如果没有，则使用InputBindings进行模板解析
        - 返回解析后的完整input数据
        """
        instance = self.get_object()

        try:
            workflow = instance.get_workflow()
            metaform = None
            for mf_ref in workflow.MetaForms or []:
                if mf_ref.get("Name") == form_name:
                    metaform = MetaForm.objects.get(
                        Name=mf_ref["Name"],
                        Version=mf_ref["Version"]
                    )
                    break

            if not metaform:
                return Response(
                    {"detail": f"未找到表单定义: {form_name}"},
                    status=status.HTTP_404_NOT_FOUND
                )
        except Exception as e:
            return Response(
                {"detail": f"获取表单定义失败: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        # 解析input数据
        resolved_input = {}
        bindings = metaform.InputBindings or {}
        ctx = dict(instance.Context or {})

        # 优先级：form_name.input.field_name > InputBindings模板解析
        for field, tmpl in bindings.items():
            # 第一优先级：检查是否有用户输入的表单数据
            form_input_key = f"{form_name}.input.{field}"
            if form_input_key in ctx:
                resolved_input[field] = ctx[form_input_key]
            else:
                # 第二优先级：模板解析
                try:
                    resolved_input[field] = render_template_string(tmpl, ctx)
                except KeyError:
                    # 模板解析失败，字段值为None
                    resolved_input[field] = None

        # 如果没有InputBindings，检查用户是否通过submit-form-data提供了数据
        if not bindings:
            input_schema = metaform.MetaSchemas.get("input", {})
            if input_schema:
                properties = input_schema.get("properties", {})
                for field_name in properties.keys():
                    form_input_key = f"{form_name}.input.{field_name}"
                    if form_input_key in ctx:
                        resolved_input[field_name] = ctx[form_input_key]
                    else:
                        # 如果没有用户输入，尝试从Context顶层获取（向后兼容）
                        if field_name in ctx:
                            resolved_input[field_name] = ctx[field_name]
                        else:
                            resolved_input[field_name] = None

        # 使用序列化器验证和序列化返回数据
        response_data = {
            "form_name": form_name,
            "resolved_input": resolved_input,
            "input_schema": metaform.MetaSchemas.get("input", {}),
            "input_bindings": bindings
        }

        serializer = FormInputResponseSerializer(data=response_data)
        serializer.is_valid(raise_exception=True)
        return Response(serializer.data)

    # GET /instances/{id}/form/{form_name}/output
    @action(detail=True, methods=["get"], url_path=r"form/(?P<form_name>[^/]+)/output", name="get_form_output")
    def get_form_output(self, request, pk=None, form_name: str = ""):
        """
        获取表单的解析后output值：
        - 从Context中获取form_name.output.field_name
        - 如果没有，则从Executions中获取Output
        - 返回解析后的完整output数据
        """
        instance = self.get_object()

        try:
            workflow = instance.get_workflow()
            metaform = None
            for mf_ref in workflow.MetaForms or []:
                if mf_ref.get("Name") == form_name:
                    metaform = MetaForm.objects.get(
                        Name=mf_ref["Name"],
                        Version=mf_ref["Version"]
                    )
                    break

            if not metaform:
                return Response(
                    {"detail": f"未找到表单定义: {form_name}"},
                    status=status.HTTP_404_NOT_FOUND
                )
        except Exception as e:
            return Response(
                {"detail": f"获取表单定义失败: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

        # 解析output数据
        resolved_output = {}
        ctx = dict(instance.Context or {})
        executions = dict(instance.Executions or {})

        # 优先级：form_name.output.field_name > Executions.Output > 模板解析
        output_schema = metaform.MetaSchemas.get("output", {})
        if output_schema:
            properties = output_schema.get("properties", {})
            for field_name in properties.keys():
                # 第一优先级：检查Context中是否有form_name.output.field_name
                form_output_key = f"{form_name}.output.{field_name}"
                if form_output_key in ctx:
                    resolved_output[field_name] = ctx[form_output_key]
                else:
                    # 第二优先级：从Executions中获取Output
                    ex = executions.get(form_name, {})
                    if ex.get("Output") and isinstance(ex["Output"], dict):
                        resolved_output[field_name] = ex["Output"].get(
                            field_name)
                    else:
                        resolved_output[field_name] = None

        # 如果没有output schema，尝试从Executions中获取完整的Output
        if not resolved_output:
            ex = executions.get(form_name, {})
            if ex.get("Output"):
                resolved_output = ex["Output"]
        else:
            ex = executions.get(form_name, {})

        # 使用序列化器验证和序列化返回数据
        response_data = {
            "form_name": form_name,
            "resolved_output": resolved_output,
            "output_schema": output_schema,
            "execution_status": ex.get("Status") if ex else None
        }

        serializer = FormOutputResponseSerializer(data=response_data)
        serializer.is_valid(raise_exception=True)
        return Response(serializer.data)

    # POST /instances/{id}/trigger/{form_name}
    @action(detail=True, methods=["post"], url_path=r"trigger/(?P<form_name>[^/]+)")
    def trigger(self, request, pk=None, form_name: str = ""):
        """
        手动触发指定表单：
        - 仅允许 Status=READY 且 Trigger=manual 的项
        - 执行表单逻辑，把 Output 写入 Context
        - 生产中请改为分发到异步执行器
        """
        instance = self.get_object()

        # 检查是否可以触发
        executions = dict(instance.Executions or {})
        ex = executions.get(form_name) or {}
        if ex.get("Status") != "READY" or ex.get("Trigger") != "manual":
            return Response({"detail": "该任务不可手动触发或尚未就绪。"}, status=400)

        # 标记运行
        ex["Status"] = "RUNNING"
        executions[form_name] = ex
        instance.Executions = executions
        instance.save(update_fields=["Executions", "updated_at"])

        # 假执行：把 ResolvedInput 回显为 Output
        resolved_input = ex.get("ResolvedInput", {})
        output = {"echo": resolved_input,
                  "finished_at": timezone.now().isoformat()}
        ex["Output"] = output
        ex["Status"] = "DONE"
        executions[form_name] = ex

        # 更新Context
        ctx = dict(instance.Context or {})
        if isinstance(output, dict):
            ctx.update(output)
        instance.Context = ctx

        # 记录历史
        hist = list(instance.TriggerHistory or [])
        hist.append({
            "FormName": form_name,
            "Input": resolved_input,
            "Output": output,
            "Status": "DONE",
            "At": timezone.now().isoformat()
        })
        instance.TriggerHistory = hist

        # 保存并再次评估（可能带动后续自动任务）
        instance.save(update_fields=["Executions",
                      "Context", "TriggerHistory", "updated_at"])
        evaluate_instance(instance)
        return Response(DetailInstanceSerializer(instance).data, status=status.HTTP_200_OK)
