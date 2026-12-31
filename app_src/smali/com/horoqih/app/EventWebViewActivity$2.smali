.class Lcom/horoqih/app/EventWebViewActivity$2;
.super Landroid/webkit/WebChromeClient;
.source "EventWebViewActivity.java"


# instance fields
.field final synthetic this$0:Lcom/horoqih/app/EventWebViewActivity;


# direct methods
.method constructor <init>(Lcom/horoqih/app/EventWebViewActivity;)V
    .locals 0

    iput-object p1, p0, Lcom/horoqih/app/EventWebViewActivity$2;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    invoke-direct {p0}, Landroid/webkit/WebChromeClient;-><init>()V

    return-void
.end method


# virtual methods
.method public onPermissionRequest(Landroid/webkit/PermissionRequest;)V
    .locals 3

    invoke-virtual {p1}, Landroid/webkit/PermissionRequest;->getOrigin()Landroid/net/Uri;

    move-result-object v0

    if-eqz v0, :cond_0

    iget-object v1, p0, Lcom/horoqih/app/EventWebViewActivity$2;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    invoke-virtual {v0}, Landroid/net/Uri;->toString()Ljava/lang/String;

    move-result-object v0

    invoke-static {v1, v0}, Lcom/horoqih/app/EventWebViewActivity;->access$200(Lcom/horoqih/app/EventWebViewActivity;Ljava/lang/String;)Ljava/lang/String;

    move-result-object v0

    iget-object v1, p0, Lcom/horoqih/app/EventWebViewActivity$2;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    invoke-virtual {v1}, Lcom/horoqih/app/EventWebViewActivity;->getConfiguredUrl()Ljava/lang/String;

    move-result-object v2

    invoke-static {v1, v2}, Lcom/horoqih/app/EventWebViewActivity;->access$200(Lcom/horoqih/app/EventWebViewActivity;Ljava/lang/String;)Ljava/lang/String;

    move-result-object v1

    invoke-virtual {v0, v1}, Ljava/lang/String;->equalsIgnoreCase(Ljava/lang/String;)Z

    move-result v0

    if-eqz v0, :cond_0

    iget-object v0, p0, Lcom/horoqih/app/EventWebViewActivity$2;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    const-string v1, "android.permission.CAMERA"

    invoke-virtual {v0, v1}, Lcom/horoqih/app/EventWebViewActivity;->checkSelfPermission(Ljava/lang/String;)I

    move-result v0

    if-nez v0, :cond_0

    const/4 v0, 0x1

    new-array v0, v0, [Ljava/lang/String;

    const/4 v1, 0x0

    const-string v2, "android.webkit.resource.VIDEO_CAPTURE"

    aput-object v2, v0, v1

    invoke-virtual {p1, v0}, Landroid/webkit/PermissionRequest;->grant([Ljava/lang/String;)V

    return-void

    :cond_0
    invoke-virtual {p1}, Landroid/webkit/PermissionRequest;->deny()V

    return-void
.end method
