from typing import Any, Dict, List

from django.core.exceptions import ObjectDoesNotExist, ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import MetaForm, Workflow, Instance


# -------------------------------
# 一些通用约束（可按需调整）
# -------------------------------
MAX_JSON_BYTES_LIST = 64 * 1024      # 列表接口中的 JSON 字段大小上限（字节），避免巨型负载
MAX_JSON_BYTES_DETAIL = 512 * 1024   # 详情接口 JSON 上限
MAX_CONTEXT_BYTES_PATCH = 256 * 1024  # Context patch 上限，避免过大


def _approx_json_size(value: Any) -> int:
    # 粗略估算序列化后的长度（不做 json.dumps 以节省开销）
    try:
        txt = str(value)
    except Exception:
        txt = repr(value)
    return len(txt.encode("utf-8"))


# =========================================================
# MetaForm
# =========================================================

class CreateMetaFormSerializer(serializers.ModelSerializer):
    """
    - 可写：Name, Version, Description, MetaSchemas, HandlerRef, Trigger, InputBindings
    - 只读：created_at, updated_at
    - 校验点：unique_together、MetaSchemas/HandlerRef 大小
    """
    class Meta:
        model = MetaForm
        fields = "__all__"
        read_only_fields = ["created_at", "updated_at"]

    def validate(self, attrs):
        # 大小控制（处理难度 & 传输长度）
        for k in ("MetaSchemas", "HandlerRef", "InputBindings"):
            if k in attrs and _approx_json_size(attrs[k]) > MAX_JSON_BYTES_DETAIL:
                raise serializers.ValidationError({k: "JSON 体积过大，建议拆分或精简。"})

        # unique_together 友好提示
        name = attrs.get("Name", getattr(self.instance, "Name", None))
        version = attrs.get("Version", getattr(self.instance, "Version", None))
        if name is not None and version is not None:
            exists = MetaForm.objects.filter(Name=name, Version=version)
            if self.instance:
                exists = exists.exclude(pk=self.instance.pk)
            if exists.exists():
                raise serializers.ValidationError("同名同版本的元表单已存在。")
        return attrs


class ListMetaFormSerializer(serializers.ModelSerializer):
    """
    - 列表视图尽量轻量：保留必要信息，避免 MetaSchemas 全量下发
    - 若确实需要，可改成只下发 MetaSchemas 的摘要或字段计数
    """
    MetaSchemasSummary = serializers.SerializerMethodField()

    class Meta:
        model = MetaForm
        fields = [
            "id", "Name", "Version", "Trigger", "HandlerRef",
            "InputBindings", "Description", "MetaSchemasSummary",
            "created_at", "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def get_MetaSchemasSummary(self, obj: MetaForm) -> Dict[str, Any]:
        ms = obj.MetaSchemas or {}
        # 只给出 keys 与大概大小，避免巨型 schema 影响列表加载
        return {
            "keys": list(ms.keys()),
            "approx_size": _approx_json_size(ms),
        }


class DetailMetaFormSerializer(serializers.ModelSerializer):
    """
    - 详情视图返回完整 MetaSchemas
    """
    class Meta:
        model = MetaForm
        fields = [
            "id", "Name", "Version", "Trigger", "HandlerRef",
            "MetaSchemas", "InputBindings", "Description",
            "created_at", "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]


# =========================================================
# Workflow
# =========================================================

class CreateWorkflowSerializer(serializers.ModelSerializer):
    """
    - 可写：Name, Version, MetaForms
    - 只读：created_at, updated_at
    - 校验：unique_together & MetaForms 合法性（Name/Version 必填）
    """
    class Meta:
        model = Workflow
        fields = "__all__"
        read_only_fields = ["created_at", "updated_at"]

    def validate(self, attrs):
        name = attrs.get("Name", getattr(self.instance, "Name", None))
        version = attrs.get("Version", getattr(self.instance, "Version", None))
        if name is not None and version is not None:
            exists = Workflow.objects.filter(Name=name, Version=version)
            if self.instance:
                exists = exists.exclude(pk=self.instance.pk)
            if exists.exists():
                raise serializers.ValidationError("同名同版本的工作流已存在。")

        metaforms = attrs.get("MetaForms", getattr(
            self.instance, "MetaForms", [])) or []
        if not isinstance(metaforms, list):
            raise serializers.ValidationError({"MetaForms": "应为列表。"})
        for idx, mf in enumerate(metaforms):
            if not isinstance(mf, dict) or "Name" not in mf or "Version" not in mf:
                raise serializers.ValidationError(
                    {"MetaForms": f"第 {idx} 项缺少 Name/Version。"})
        return attrs


class ListWorkflowSerializer(serializers.ModelSerializer):
    """
    - 列表轻量：不解析 MetaForms 详情
    """
    MetaFormsCount = serializers.SerializerMethodField()

    class Meta:
        model = Workflow
        fields = ["id", "Name", "Version", "MetaFormsCount",
                  "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]

    def get_MetaFormsCount(self, obj: Workflow) -> int:
        try:
            return len(obj.MetaForms or [])
        except Exception:
            return 0


class DetailWorkflowSerializer(serializers.ModelSerializer):
    """
    - 详情：保留 MetaForms 原始结构，并附带解析出的表单摘要
    """
    ResolvedMetaForms = serializers.SerializerMethodField()

    class Meta:
        model = Workflow
        fields = ["id", "Name", "Version", "MetaForms",
                  "ResolvedMetaForms", "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]

    def get_ResolvedMetaForms(self, obj: Workflow) -> List[Dict[str, Any]]:
        results = []
        for mf in (obj.MetaForms or []):
            name, ver = mf.get("Name"), mf.get("Version")
            try:
                m = MetaForm.objects.get(Name=name, Version=ver)
                results.append({
                    "Name": m.Name,
                    "Version": m.Version,
                    "Trigger": m.Trigger,
                    "HandlerRef": m.HandlerRef,
                    "MetaSchemasSummary": {
                        "keys": list((m.MetaSchemas or {}).keys()),
                        "approx_size": _approx_json_size(m.MetaSchemas or {}),
                    },
                    "updated_at": m.updated_at,
                })
            except ObjectDoesNotExist:
                results.append({"Name": name, "Version": ver, "missing": True})
        return results


# =========================================================
# Instance
# =========================================================

class CreateInstanceSerializer(serializers.ModelSerializer):
    """
    - 可写：WorkflowName, WorkflowVersion, Context
    - 只读：Status/Executions/TriggerHistory/created_at/updated_at
    - 校验：工作流存在性；Context 类型与大小
    """
    class Meta:
        model = Instance
        fields = "__all__"
        read_only_fields = ["Status", "Executions",
                            "TriggerHistory", "created_at", "updated_at"]

    def validate(self, attrs):
        # 校验工作流是否存在（逻辑外键）
        name = attrs.get("WorkflowName")
        ver = attrs.get("WorkflowVersion")
        if not Workflow.objects.filter(Name=name, Version=ver).exists():
            raise serializers.ValidationError("指定的工作流不存在（Name+Version）。")

        # Context 类型与大小
        ctx = attrs.get("Context", {})
        if ctx is None:
            attrs["Context"] = {}
        elif not isinstance(ctx, dict):
            raise serializers.ValidationError({"Context": "必须是对象(dict)。"})
        if _approx_json_size(attrs["Context"]) > MAX_JSON_BYTES_DETAIL:
            raise serializers.ValidationError(
                {"Context": "Context 过大，请精简或拆分。"})

        return attrs

    def create(self, validated_data):
        # 初始化状态/执行信息
        validated_data.setdefault("Status", "RUNNING")
        validated_data.setdefault("Executions", {})
        validated_data.setdefault("TriggerHistory", [])
        return super().create(validated_data)


class ListInstanceSerializer(serializers.ModelSerializer):
    """
    - 列表轻量：不返回巨型 Context/Executions（或由产品权衡）
    - 这里保留少量运行态信息，便于列表页筛选
    """
    class Meta:
        model = Instance
        fields = ["id", "WorkflowName", "WorkflowVersion",
                  "Status", "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]


class DetailInstanceSerializer(serializers.ModelSerializer):
    """
    - 详情：返回完整运行态 + 解析后的 Workflow 与 MetaForms 列表（轻量摘要）
    """
    Workflow = serializers.SerializerMethodField()
    MetaForms = serializers.SerializerMethodField()

    class Meta:
        model = Instance
        fields = [
            "id",
            "WorkflowName", "WorkflowVersion", "Status",
            "Context", "Executions", "TriggerHistory",
            "Workflow", "MetaForms",
            "created_at", "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def get_Workflow(self, obj: Instance) -> Dict[str, Any]:
        try:
            wf = obj.get_workflow()
        except DjangoValidationError:
            return {}
        except ObjectDoesNotExist:
            return {}
        return {
            "Name": wf.Name,
            "Version": wf.Version,
            "MetaFormsCount": len(wf.MetaForms or []),
            "updated_at": wf.updated_at,
        }

    def get_MetaForms(self, obj: Instance) -> List[Dict[str, Any]]:
        # 根据 Workflow.MetaForms 解析表单摘要，避免一次性下发完整 MetaSchemas
        try:
            wf = obj.get_workflow()
        except Exception:
            return []
        results = []
        for mf in (wf.MetaForms or []):
            name, ver = mf.get("Name"), mf.get("Version")
            try:
                m = MetaForm.objects.get(Name=name, Version=ver)
                results.append({
                    "Name": m.Name,
                    "Version": m.Version,
                    "Trigger": m.Trigger,
                    "HandlerRef": m.HandlerRef,
                    "MetaSchemasSummary": {
                        "keys": list((m.MetaSchemas or {}).keys()),
                        "approx_size": _approx_json_size(m.MetaSchemas or {}),
                    },
                    "updated_at": m.updated_at,
                })
            except ObjectDoesNotExist:
                results.append({"Name": name, "Version": ver, "missing": True})
        return results


# =========================================================
# Form Input/Output 序列化器
# =========================================================

class FormInputResponseSerializer(serializers.Serializer):
    """表单Input接口返回的序列化器"""
    form_name = serializers.CharField(help_text="表单名称")
    resolved_input = serializers.DictField(
        child=serializers.JSONField(allow_null=True),
        help_text="解析后的输入数据"
    )
    input_schema = serializers.DictField(
        child=serializers.JSONField(),
        help_text="输入数据的JSON Schema定义"
    )
    input_bindings = serializers.DictField(
        child=serializers.JSONField(),
        help_text="输入字段绑定配置"
    )


class FormOutputResponseSerializer(serializers.Serializer):
    """表单Output接口返回的序列化器"""
    form_name = serializers.CharField(help_text="表单名称")
    resolved_output = serializers.DictField(
        child=serializers.JSONField(allow_null=True),
        help_text="解析后的输出数据"
    )
    output_schema = serializers.DictField(
        child=serializers.JSONField(),
        help_text="输出数据的JSON Schema定义"
    )
    execution_status = serializers.CharField(
        allow_null=True,
        help_text="表单执行状态"
    )


# =========================================================
# 额外：用于 PATCH Context 的精简序列化器（可选）
# =========================================================

class PatchInstanceContextSerializer(serializers.Serializer):
    """
    用于增量更新 Context（/instances/{id}/context/patch）：
      - 仅允许 dict 合并
      - 控制体积
    """
    Context = serializers.DictField(required=True)

    def validate_Context(self, value):
        if _approx_json_size(value) > MAX_CONTEXT_BYTES_PATCH:
            raise serializers.ValidationError("Context 体积过大，请分批提交。")
        return value

    def update(self, instance: Instance, validated_data):
        ctx_patch = validated_data["Context"]
        base = instance.Context or {}
        # 浅合并；如需深合并可自定义
        base.update(ctx_patch)
        instance.Context = base
        instance.save(update_fields=["Context", "updated_at"])
        return instance

    def create(self, validated_data):
        raise NotImplementedError
