// SPDX-License-Identifier: Apache-2.0
// Local verification overlay, not part of the upstream patch or Rust runtime.
package extensions

import (
	"os"
	"path/filepath"
	"testing"

	core "github.com/envoyproxy/go-control-plane/envoy/config/core/v3"
	httpwasm "github.com/envoyproxy/go-control-plane/envoy/extensions/filters/http/wasm/v3"
	"google.golang.org/protobuf/encoding/protojson"
	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/structpb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	extensions "istio.io/api/extensions/v1alpha1"
	"istio.io/istio/pilot/pkg/model"
	"istio.io/istio/pilot/pkg/util/protoconv"
	"istio.io/istio/pkg/config"
	wasmagent "istio.io/istio/pkg/wasm"
)

type veilguardSyntheticCache struct{}

func (*veilguardSyntheticCache) Get(source string, _ wasmagent.GetOptions) (string, error) {
	return "/lab/module.wasm", nil
}
func (*veilguardSyntheticCache) Cleanup() {}

// TestVeilGuardExportHostOptions runs the actual patched translation, model
// builder, and agent rewrite. Only the artifact cache fetch is stubbed: real
// OCI fetch/checksum tests remain a separate acceptance gate.
func TestVeilGuardExportHostOptions(t *testing.T) {
	directory := os.Getenv("VEILGUARD_HOST_CONFIG_DIR")
	if directory == "" {
		t.Skip("local verification export not requested")
	}
	guest, err := structpb.NewStruct(map[string]any{
		"schema_version": "phase1.v1alpha1", "mode": "synthetic_probe", "direction": "both",
		"max_body_bytes": 64, "max_active_streams": 8, "buffer_timeout_ms": 500,
		"require_peer_identity": false, "acknowledge_lab_only": true,
	})
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		name  string
		value *wrapperspb.BoolValue
	}{
		{"unset", nil}, {"false", wrapperspb.Bool(false)}, {"true", wrapperspb.Bool(true)},
	} {
		translated := translateWasmPlugin(config.Config{
			Meta: config.Meta{Name: "synthetic", Namespace: "synthetic", ResourceVersion: "1"},
			Spec: &extensions.WasmPlugin{
				Url: "oci://example.invalid/synthetic", Type: extensions.PluginType_HTTP,
				FailStrategy: extensions.FailStrategy_FAIL_CLOSE, PluginConfig: guest,
				AllowOnHeadersStopIteration: tc.value,
			},
		})
		wrapper := &model.TrafficExtensionWrapper{
			TrafficExtension: translated.Spec.(*extensions.TrafficExtension),
			Name:             translated.Name, Namespace: translated.Namespace, ResourceVersion: "1",
		}
		built := wrapper.BuildHTTPWasmFilter()
		resources := []*anypb.Any{protoconv.MessageToAny(&core.TypedExtensionConfig{
			Name: "veilguard", TypedConfig: protoconv.MessageToAny(built),
		})}
		if err := wasmagent.MaybeConvertWasmExtensionConfig(resources, &veilguardSyntheticCache{}); err != nil {
			t.Fatal(err)
		}
		output := &core.TypedExtensionConfig{}
		if err := resources[0].UnmarshalTo(output); err != nil {
			t.Fatal(err)
		}
		resolved := &httpwasm.Wasm{}
		if err := output.TypedConfig.UnmarshalTo(resolved); err != nil {
			t.Fatal(err)
		}
		if resolved.Config.GetVmConfig().Code.GetLocal().GetFilename() != "/lab/module.wasm" {
			t.Fatal("expected local artifact")
		}
		data, err := (protojson.MarshalOptions{UseProtoNames: true, Indent: "  "}).Marshal(output.TypedConfig)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(directory, tc.name+".json"), data, 0600); err != nil {
			t.Fatal(err)
		}
	}
}
