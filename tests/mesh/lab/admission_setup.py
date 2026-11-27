"""Synthetic isolated mesh acceptance helper; private state stays under tmp/."""

import lab as m
import json

name = "veilguard-lab-" + m.STATE["id"]
for resource in ("validatingadmissionpolicies", "validatingadmissionpolicybindings"):
    r = m.kube("auth", "can-i", "create", resource + ".admissionregistration.k8s.io")
    assert r.stdout.strip() == "yes"


def apply_root(doc):
    assert (
        doc["kind"] in ("ValidatingAdmissionPolicy", "ValidatingAdmissionPolicyBinding")
        and doc["metadata"]["name"] == name
    )
    r = m.kube("get", doc["kind"], name, "-o", "json", check=False)
    if r.returncode == 0:
        assert json.loads(r.stdout)["metadata"]["labels"].get(m.OWNER) == m.STATE["id"]
    elif "NotFound" not in r.stderr:
        raise RuntimeError("Cannot verify admission resource ownership")
    m.kube("apply", "-f", "-", doc=doc)


for kind in ("sidecar", "ambient", "gateway"):
    m.apply(
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": m.metadata("veilguard-maintenance", kind),
            "data": {"phase": "maintenance"},
        }
    )
apply_root(
    {
        "apiVersion": "admissionregistration.k8s.io/v1",
        "kind": "ValidatingAdmissionPolicy",
        "metadata": m.metadata(name),
        "spec": {
            "failurePolicy": "Fail",
            "paramKind": {"apiVersion": "v1", "kind": "ConfigMap"},
            "matchConstraints": {
                "namespaceSelector": {"matchLabels": {m.OWNER: m.STATE["id"]}},
                "resourceRules": [
                    {
                        "apiGroups": ["extensions.istio.io"],
                        "apiVersions": ["v1alpha1"],
                        "operations": ["CREATE", "UPDATE", "DELETE"],
                        "resources": ["wasmplugins"],
                    }
                ],
            },
            "validations": [
                {
                    "expression": "params.data.phase == 'maintenance'",
                    "message": "VeilGuard pair is sealed; verified maintenance is required.",
                }
            ],
        },
    }
)
apply_root(
    {
        "apiVersion": "admissionregistration.k8s.io/v1",
        "kind": "ValidatingAdmissionPolicyBinding",
        "metadata": m.metadata(name),
        "spec": {
            "policyName": name,
            "validationActions": ["Deny"],
            "paramRef": {
                "name": "veilguard-maintenance",
                "parameterNotFoundAction": "Deny",
            },
            "matchResources": {
                "namespaceSelector": {"matchLabels": {m.OWNER: m.STATE["id"]}}
            },
        },
    }
)
print(
    "Native admission guard installed, scoped only to the owned test namespaces; maintenance currently enabled.",
    flush=True,
)
