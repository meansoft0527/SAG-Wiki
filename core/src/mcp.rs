use crate::{sag_mcp::SagTools, types::{McpCredentials, McpServer, McpToolInfo}};
use anyhow::{bail, Context, Result};
use rmcp::{
    model::{CallToolRequest, CallToolRequestParams, ClientRequest, ServerResult},
    service::{PeerRequestOptions, RunningService},
    transport::{
        streamable_http_client::StreamableHttpClientTransportConfig, StreamableHttpClientTransport,
        TokioChildProcess,
    },
    RoleClient, RoleServer, ServiceExt,
};
use serde_json::{json, Value};
use std::{
    collections::{BTreeMap, HashMap},
    time::Duration,
};
use tokio_util::sync::CancellationToken;

type Client = RunningService<RoleClient, ()>;
#[derive(Clone)]
pub struct ExternalTool {
    pub server_name: String,
    pub name: String,
    pub require_confirmation: bool,
    pub builtin: bool,
    client_index: usize,
}
pub struct McpSession {
    clients: Vec<Client>,
    pub definitions: Vec<Value>,
    routes: HashMap<String, ExternalTool>,
    timeout: u64,
    builtin: Option<RunningService<RoleServer, SagTools>>,
}
pub fn validate(server: &McpServer) -> Result<()> {
    if server.id.is_empty() || server.name.trim().is_empty() {
        bail!("请填写 MCP 服务名称")
    }
    match server.transport.as_str() {
        "http" => {
            let url = reqwest::Url::parse(&server.url).context("MCP 地址无效")?;
            if !matches!(url.scheme(), "http" | "https") {
                bail!("MCP 地址必须使用 HTTP 或 HTTPS")
            }
        }
        "stdio" => {
            if server.command.trim().is_empty() {
                bail!("请填写 MCP 启动命令")
            }
        }
        _ => bail!("不支持的 MCP 连接方式"),
    }
    Ok(())
}
async fn connect(
    server: &McpServer,
    secrets: &McpCredentials,
    http: &reqwest::Client,
    timeout: u64,
    cancel: &CancellationToken,
) -> Result<Client> {
    validate(server)?;
    let future = async {
        if server.transport == "stdio" {
            let mut command = tokio::process::Command::new(&server.command);
            command.args(&server.args).envs(&secrets.env);
            Ok(().serve(TokioChildProcess::new(command)?).await?)
        } else {
            let mut config = StreamableHttpClientTransportConfig::with_uri(server.url.clone());
            for (name, value) in &secrets.headers {
                config.custom_headers.insert(
                    name.parse().context("MCP 请求头名称无效")?,
                    value.parse().context("MCP 请求头值无效")?,
                );
            }
            Ok(()
                .serve(StreamableHttpClientTransport::with_client(
                    http.clone(),
                    config,
                ))
                .await?)
        }
    };
    tokio::select! {
        _=cancel.cancelled()=>bail!("已停止"),
        result=tokio::time::timeout(Duration::from_secs(timeout),future)=>result.context("MCP 连接超时")?,
    }
}
impl McpSession {
    fn tool_timeout(&self, tool: &ExternalTool) -> Duration {
        // One search includes cold model startup and multiple scoring requests.
        // The model/network timeout is a per-request limit, not this aggregate.
        Duration::from_secs(if tool.builtin && tool.name == "search" {
            self.timeout.max(900)
        } else { self.timeout })
    }
    pub async fn open(
        servers: Vec<(McpServer, McpCredentials)>,
        http: &reqwest::Client,
        timeout: u64,
        cancel: &CancellationToken,
        selections: &BTreeMap<String, Vec<String>>,
    ) -> Result<Self> {
        let mut session = Self {
            clients: vec![],
            definitions: vec![],
            routes: HashMap::new(),
            timeout,
            builtin: None,
        };
        for (server, secrets) in servers {
            let allowed = selections.get(&server.id);
            if allowed.is_some_and(Vec::is_empty) {
                continue;
            }
            let client = connect(&server, &secrets, http, timeout, cancel)
                .await
                .with_context(|| format!("无法连接 MCP 服务 {}", server.name))?;
            let tools = tokio::select! {
                _=cancel.cancelled()=>bail!("已停止"),
                result=tokio::time::timeout(Duration::from_secs(timeout),client.list_all_tools())=>result.context("获取 MCP 工具列表超时")??,
            };
            let client_index = session.clients.len();
            for (index, tool) in tools.into_iter().enumerate() {
                if allowed.is_some_and(|names| !names.iter().any(|name| name == tool.name.as_ref()))
                {
                    continue;
                }
                let name = format!("mcp_{client_index}_{index}");
                session.definitions.push(json!({"type":"function","function":{"name":name,"description":format!("{} / {}: {}",server.name,tool.name,tool.description.as_deref().unwrap_or("")),"parameters":tool.input_schema}}));
                session.routes.insert(
                    name,
                    ExternalTool {
                        server_name: server.name.clone(),
                        name: tool.name.to_string(),
                        require_confirmation: server.require_confirmation,
                        builtin: false,
                        client_index,
                    },
                );
            }
            session.clients.push(client);
        }
        Ok(session)
    }
    pub async fn attach_sag(&mut self, tools: SagTools) -> Result<()> {
        let (server_io, client_io) = tokio::io::duplex(65536);
        let (server, client) = tokio::join!(tools.serve(server_io), ().serve(client_io));
        self.builtin = Some(server.context("无法启动内置 SAG MCP")?);
        let client = client.context("无法连接内置 SAG MCP")?;
        let client_index = self.clients.len();
        for tool in client.list_all_tools().await? {
            let name = format!("sag2_{}", tool.name);
            self.definitions.push(json!({"type":"function","function":{"name":name,"description":tool.description,"parameters":tool.input_schema}}));
            self.routes.insert(name, ExternalTool { server_name:"SAG".into(), name:tool.name.into(), require_confirmation:false, builtin:true, client_index });
        }
        self.clients.push(client);
        Ok(())
    }
    pub fn tool(&self, name: &str) -> Option<&ExternalTool> {
        self.routes.get(name)
    }
    pub async fn call(
        &self,
        name: &str,
        arguments: Value,
        cancel: &CancellationToken,
    ) -> Result<Value> {
        let tool = self
            .routes
            .get(name)
            .context("模型请求了未绑定的 MCP 工具")?;
        let arguments = arguments
            .as_object()
            .context("MCP 工具参数必须是 JSON 对象")?
            .clone();
        let request = CallToolRequestParams::new(tool.name.clone()).with_arguments(arguments);
        if tool.builtin {
            let mut handle = self.clients[tool.client_index].send_cancellable_request(
                ClientRequest::CallToolRequest(CallToolRequest::new(request)), PeerRequestOptions::no_options(),
            ).await?;
            let timeout = self.tool_timeout(tool);
            let result = tokio::select! {
                _ = cancel.cancelled() => None,
                result = tokio::time::timeout(timeout, &mut handle.rx) => Some(result),
            };
            let response = match result {
                Some(Ok(response)) => response??,
                result => {
                    let stopped = result.is_none();
                    let _ = tokio::time::timeout(Duration::from_secs(1),
                        handle.cancel(Some(if stopped { "user stopped" } else { "tool timeout" }.into()))).await;
                    if stopped { bail!("已停止") }
                    bail!("内置 SAG / {} 超过 {} 秒总时间限制；已停止本次工具请求", tool.name, timeout.as_secs())
                }
            };
            return match response {
                ServerResult::CallToolResult(result) => Ok(serde_json::to_value(result)?),
                _ => bail!("内置 SAG 工具返回了无效响应"),
            };
        }
        let result = tokio::select! {
            _=cancel.cancelled()=>bail!("已停止"),
            result=tokio::time::timeout(Duration::from_secs(self.timeout),self.clients[tool.client_index].call_tool(request))=>result.context("MCP 工具调用超时")??,
        };
        Ok(serde_json::to_value(result)?)
    }
}
pub async fn test(
    server: &McpServer,
    secrets: &McpCredentials,
    http: &reqwest::Client,
    timeout: u64,
) -> Result<Vec<McpToolInfo>> {
    let client = connect(server, secrets, http, timeout, &CancellationToken::new()).await?;
    let tools = tokio::time::timeout(Duration::from_secs(timeout), client.list_all_tools())
        .await
        .context("获取 MCP 工具列表超时")??;
    Ok(tools
        .into_iter()
        .map(|t| McpToolInfo {
            name: t.name.to_string(),
            description: t.description.map(|v| v.into_owned()).unwrap_or_default(),
        })
        .collect())
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;
    struct SlowBuiltin(std::sync::Arc<std::sync::atomic::AtomicBool>);
    impl rmcp::ServerHandler for SlowBuiltin {
        fn get_info(&self) -> rmcp::model::ServerConfig {
            let mut info = rmcp::model::ServerConfig::default();
            info.capabilities = rmcp::model::ServerCapabilities::builder().enable_tools().build();
            info
        }
        async fn call_tool(&self, request: CallToolRequestParams, context: rmcp::service::RequestContext<RoleServer>)
            -> std::result::Result<rmcp::model::CallToolResponse, rmcp::ErrorData> {
            struct Retired(std::sync::Arc<std::sync::atomic::AtomicBool>);
            impl Drop for Retired { fn drop(&mut self) { self.0.store(true, std::sync::atomic::Ordering::SeqCst); } }
            let _retired = Retired(self.0.clone());
            let delay = match request.name.as_ref() { "search" => 1250, "read" => 10000, _ => 0 };
            tokio::select! {
                _ = context.ct.cancelled() => return Ok(rmcp::model::CallToolResult::error(vec![rmcp::model::ContentBlock::text("cancelled")]).into()),
                _ = tokio::time::sleep(Duration::from_millis(delay)) => {},
            }
            Ok(rmcp::model::CallToolResult::success(vec![rmcp::model::ContentBlock::text("finished")]).into())
        }
    }
    async fn fake_builtin(timeout: u64) -> (McpSession, RunningService<RoleServer, SlowBuiltin>, std::sync::Arc<std::sync::atomic::AtomicBool>) {
        let retired = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
        let (server_io, client_io) = tokio::io::duplex(65536);
        let (server, client) = tokio::join!(SlowBuiltin(retired.clone()).serve(server_io), ().serve(client_io));
        let mut session = McpSession::open(vec![], &reqwest::Client::new(), timeout, &CancellationToken::new(), &Default::default()).await.unwrap();
        session.clients.push(client.unwrap());
        for name in ["search", "read", "calculate"] {
            session.routes.insert(format!("sag2_{name}"), ExternalTool { server_name:"SAG".into(), name:name.into(), require_confirmation:false, builtin:true, client_index:0 });
        }
        (session, server.unwrap(), retired)
    }
    #[tokio::test]
    async fn builtin_search_outlives_per_request_deadline() {
        let (session, _server, _) = fake_builtin(1).await;
        let start = std::time::Instant::now();
        let result = session.call("sag2_search", json!({}), &CancellationToken::new()).await.unwrap();
        assert!(start.elapsed() >= Duration::from_secs(1));
        assert_eq!(result["content"][0]["text"], "finished");
        assert_eq!(session.tool_timeout(session.tool("sag2_search").unwrap()), Duration::from_secs(900));
        assert_eq!(session.tool_timeout(session.tool("sag2_read").unwrap()), Duration::from_secs(1));
    }
    #[tokio::test]
    async fn builtin_timeout_retires_only_its_request() {
        let (session, _server, retired) = fake_builtin(1).await;
        let cancel = CancellationToken::new();
        let error = session.call("sag2_read", json!({}), &cancel).await.unwrap_err();
        assert!(error.to_string().contains("1 秒总时间限制"));
        tokio::time::timeout(Duration::from_secs(1), async {
            while !retired.load(std::sync::atomic::Ordering::SeqCst) { tokio::time::sleep(Duration::from_millis(10)).await; }
        }).await.unwrap();
        assert!(!cancel.is_cancelled());
        assert!(session.call("sag2_calculate", json!({}), &cancel).await.is_ok());
    }
    #[tokio::test]
    async fn builtin_search_remains_immediately_cancellable() {
        let (session, _server, _) = fake_builtin(1).await;
        let cancel = CancellationToken::new();
        let signal = cancel.clone();
        tokio::spawn(async move { tokio::time::sleep(Duration::from_millis(50)).await; signal.cancel(); });
        let start = std::time::Instant::now();
        assert!(session.call("sag2_search", json!({}), &cancel).await.unwrap_err().to_string().contains("已停止"));
        assert!(start.elapsed() < Duration::from_secs(1));
    }
    pub fn python_command() -> &'static str {
        if cfg!(windows) { "python" } else { "python3" }
    }
    pub fn local_server() -> McpServer {
        McpServer {
            id: "test".into(),
            name: "测试 MCP".into(),
            transport: "stdio".into(),
            command: python_command().into(),
            args: vec![format!(
                "{}/../tests/mock_mcp.py",
                env!("CARGO_MANIFEST_DIR")
            )],
            ..Default::default()
        }
    }
    #[tokio::test]
    async fn stdio_discovery_arguments_credentials_and_error_results() {
        let mut credentials = McpCredentials::default();
        credentials
            .env
            .insert("MCP_TEST_SUFFIX".into(), "-from-env".into());
        let token = CancellationToken::new();
        let session = McpSession::open(
            vec![(local_server(), credentials)],
            &reqwest::Client::new(),
            5,
            &token,
            &Default::default(),
        )
        .await
        .unwrap();
        assert_eq!(session.definitions.len(), 2);
        assert_eq!(session.tool("mcp_0_0").unwrap().name, "echo");
        let result = session
            .call("mcp_0_0", json!({"text":"hello","fail":true}), &token)
            .await
            .unwrap();
        assert_eq!(result["content"][0]["text"], "hello-from-env");
        assert_eq!(result["isError"], true);
        assert!(session.call("unbound", json!({}), &token).await.is_err());
        assert!(session.call("mcp_0_0", json!([]), &token).await.is_err());
    }
    #[tokio::test]
    async fn only_selected_tools_are_exposed_and_callable() {
        let token = CancellationToken::new();
        let http = reqwest::Client::new();
        let selected = BTreeMap::from([("test".into(), vec!["reverse".into()])]);
        let session = McpSession::open(
            vec![(local_server(), Default::default())],
            &http,
            5,
            &token,
            &selected,
        )
        .await
        .unwrap();
        assert_eq!(session.definitions.len(), 1);
        assert!(session.tool("mcp_0_0").is_none());
        assert_eq!(session.tool("mcp_0_1").unwrap().name, "reverse");
        assert!(session
            .call("mcp_0_0", json!({"text":"disabled"}), &token)
            .await
            .is_err());
        let result = session
            .call("mcp_0_1", json!({"text":"abc"}), &token)
            .await
            .unwrap();
        assert_eq!(result["content"][0]["text"], "cba");
        let mut disabled = local_server();
        disabled.command = "/does/not/exist".into();
        let selected = BTreeMap::from([("test".into(), vec![])]);
        let session = McpSession::open(
            vec![(disabled, Default::default())],
            &http,
            5,
            &token,
            &selected,
        )
        .await
        .unwrap();
        assert!(session.definitions.is_empty());
    }
    #[tokio::test]
    async fn slow_mcp_tool_can_be_cancelled() {
        let token = CancellationToken::new();
        let session = McpSession::open(
            vec![(local_server(), McpCredentials::default())],
            &reqwest::Client::new(),
            5,
            &token,
            &Default::default(),
        )
        .await
        .unwrap();
        let cancellation = token.clone();
        tokio::spawn(async move {
            tokio::time::sleep(Duration::from_millis(50)).await;
            cancellation.cancel();
        });
        let result = session
            .call("mcp_0_0", json!({"text":"slow","delay":2}), &token)
            .await;
        assert!(result.unwrap_err().to_string().contains("已停止"));
    }
    #[tokio::test]
    #[ignore = "Requires the public DeepWiki MCP service"]
    async fn deepwiki_http_connection_and_real_tool() {
        let server = McpServer {
            id: "deepwiki".into(),
            name: "DeepWiki".into(),
            url: "https://mcp.deepwiki.com/mcp".into(),
            require_confirmation: false,
            ..Default::default()
        };
        let token = CancellationToken::new();
        let session = McpSession::open(
            vec![(server, McpCredentials::default())],
            &reqwest::Client::new(),
            90,
            &token,
            &Default::default(),
        )
        .await
        .unwrap();
        assert!(session.definitions.len() >= 3);
        let (name, _) = session
            .routes
            .iter()
            .find(|(_, t)| t.name == "read_wiki_structure")
            .unwrap();
        let result = session
            .call(
                name,
                json!({"repoName":"modelcontextprotocol/rust-sdk"}),
                &token,
            )
            .await
            .unwrap();
        assert_ne!(result["isError"], true);
        assert!(result["content"][0]["text"].as_str().unwrap().len() > 20);
        println!(
            "DeepWiki verified: {} tools; public repository structure returned",
            session.definitions.len()
        );
    }
}
