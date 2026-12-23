package com.familyparcel.app;

/** Read-channel failures only. Platform-account health never enters this state. */
final class ReadFeedback {
    private ReadFeedback() {}
    static String normalize(String code) {
        if (code == null) return "request";
        if (code.matches("auth|invalid|unconfigured|network|service|security|tls|setup_wifi|snapshot_older|cache|request")) return code;
        if (code.startsWith("invalid_route_")) return "invalid";
        return "request";
    }
    static String errorCode(Exception error) {
        if (error == null) return "request";
        String explicit = normalize(error.getMessage());
        if (!explicit.equals("request") || "request".equals(error.getMessage())) return explicit;
        if (error instanceof javax.net.ssl.SSLException) return "tls";
        if (error instanceof SecurityException) return "security";
        if (error instanceof java.net.SocketTimeoutException || error instanceof java.net.ConnectException
                || error instanceof java.net.UnknownHostException || error instanceof java.net.NoRouteToHostException
                || error instanceof java.net.SocketException || error instanceof java.io.InterruptedIOException) return "network";
        if (error instanceof java.net.URISyntaxException || error instanceof java.net.MalformedURLException
                || error instanceof IllegalArgumentException || "org.json.JSONException".equals(error.getClass().getName())) return "invalid";
        // Other IO/programming failures do not prove that the NAS or handset is offline.
        return "request";
    }
    static String httpFailure(int status) { return status == 401 || status == 403 ? "auth" : "service"; }
    static String preferFailure(String previous, String next) {
        String before=normalize(previous), after=normalize(next);
        return priority(before)>priority(after)?before:after;
    }
    private static int priority(String code) {
        if(code.matches("auth|security|tls"))return 4;
        if(code.equals("invalid"))return 3;
        if(code.equals("service"))return 2;
        return code.equals("network")?1:0;
    }
    static boolean connectionFailure(String code) { return normalize(code).matches("network|tls"); }
    static String title(String code) {
        switch(normalize(code)) {
            case "auth": return "连接授权需更新";
            case "invalid": return "清单格式无法读取";
            case "unconfigured": return "尚未设置家庭连接";
            case "network": return "连接超时或不可达";
            case "service": return "清单服务请求失败";
            case "security": return "连接权限受限";
            case "tls": return "安全连接未通过";
            case "setup_wifi": return "配对需要家庭 Wi-Fi";
            case "snapshot_older": return "保留了较新清单";
            case "cache": return "本机缓存暂未保存";
            default: return "本次清单未更新";
        }
    }
    static String reason(String code) {
        switch(normalize(code)) {
            case "auth": return "NAS 清单连接的授权未通过。请更新家庭连接；这不代表各平台账号已退出。";
            case "invalid": return "已收到响应，但内容或清单格式无法读取。请核对连接地址及 NAS 版本，无需据此重登平台账号。";
            case "unconfigured": return "先在家庭 Wi-Fi 配对，或导入已有连接文件。";
            case "network": return "清单连接超时或地址不可达，请检查手机网络、NAS 服务及内外网连接。尚未据此判定平台账号掉线。";
            case "service": return "清单入口返回了失败响应，可能是服务暂不可用或地址不匹配。手机网络连通不等于清单请求成功。";
            case "security": return "系统未允许本次连接。请检查 App 网络权限与连接设置。";
            case "tls": return "安全连接校验未通过。请检查手机时间与连接地址；不会绕过证书校验。";
            case "setup_wifi": return "首次配对请连接家里的 Wi-Fi，或导入连接文件；当前清单继续保留。";
            case "snapshot_older": return "取得的清单早于当前记录，已保留较新的包裹。NAS 导出可能仍在同步。";
            case "cache": return "清单已经更新，但未能保存到本机；退出 App 后可能只能看到更早的缓存。";
            default: return "此次未取得可用的新清单，已有包裹继续保留。可重试更新清单，或查看连接设置；这不等于平台账号异常。";
        }
    }
    static String caption(String code, boolean hasData, String stamp) {
        return title(code)+(hasData?" · 清单 "+(stamp==null||stamp.isEmpty()?"时间未知":stamp):" · 查看连接");
    }
    static String safeAddress(String endpoint) {
        try {
            java.net.URI uri=new java.net.URI(endpoint);
            String scheme=uri.getScheme(),host=uri.getHost();
            if(host==null||!("http".equals(scheme)||"https".equals(scheme)))return "未设置";
            if(host.indexOf(':')>=0&&!host.startsWith("["))host="["+host+"]";
            return scheme+"://"+host+(uri.getPort()<0?"":":"+uri.getPort());
        } catch(Exception invalid) { return "未设置"; }
    }
}
