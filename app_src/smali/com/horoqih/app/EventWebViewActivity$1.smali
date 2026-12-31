.class Lcom/horoqih/app/EventWebViewActivity$1;
.super Landroid/webkit/WebViewClient;
.source "EventWebViewActivity.java"


# instance fields
.field final synthetic this$0:Lcom/horoqih/app/EventWebViewActivity;


# direct methods
.method constructor <init>(Lcom/horoqih/app/EventWebViewActivity;)V
    .locals 0

    iput-object p1, p0, Lcom/horoqih/app/EventWebViewActivity$1;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    invoke-direct {p0}, Landroid/webkit/WebViewClient;-><init>()V

    return-void
.end method


# virtual methods
.method public onPageStarted(Landroid/webkit/WebView;Ljava/lang/String;Landroid/graphics/Bitmap;)V
    .locals 0

    iget-object p1, p0, Lcom/horoqih/app/EventWebViewActivity$1;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    invoke-static {p1}, Lcom/horoqih/app/EventWebViewActivity;->access$100(Lcom/horoqih/app/EventWebViewActivity;)Landroid/view/View;

    move-result-object p1

    if-eqz p1, :cond_0

    const/16 p2, 0x8

    invoke-virtual {p1, p2}, Landroid/view/View;->setVisibility(I)V

    :cond_0
    return-void
.end method

.method public onReceivedError(Landroid/webkit/WebView;Landroid/webkit/WebResourceRequest;Landroid/webkit/WebResourceError;)V
    .locals 0

    invoke-interface {p2}, Landroid/webkit/WebResourceRequest;->isForMainFrame()Z

    move-result p1

    if-eqz p1, :cond_0

    iget-object p1, p0, Lcom/horoqih/app/EventWebViewActivity$1;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    invoke-static {p1}, Lcom/horoqih/app/EventWebViewActivity;->access$100(Lcom/horoqih/app/EventWebViewActivity;)Landroid/view/View;

    move-result-object p1

    if-eqz p1, :cond_0

    const/4 p2, 0x0

    invoke-virtual {p1, p2}, Landroid/view/View;->setVisibility(I)V

    :cond_0
    return-void
.end method

.method public shouldOverrideUrlLoading(Landroid/webkit/WebView;Landroid/webkit/WebResourceRequest;)Z
    .locals 1

    invoke-interface {p2}, Landroid/webkit/WebResourceRequest;->getUrl()Landroid/net/Uri;

    move-result-object p1

    invoke-virtual {p1}, Landroid/net/Uri;->toString()Ljava/lang/String;

    move-result-object p1

    iget-object p2, p0, Lcom/horoqih/app/EventWebViewActivity$1;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    invoke-static {p2, p1}, Lcom/horoqih/app/EventWebViewActivity;->access$200(Lcom/horoqih/app/EventWebViewActivity;Ljava/lang/String;)Ljava/lang/String;

    move-result-object p1

    iget-object p2, p0, Lcom/horoqih/app/EventWebViewActivity$1;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    invoke-virtual {p2}, Lcom/horoqih/app/EventWebViewActivity;->getConfiguredUrl()Ljava/lang/String;

    move-result-object v0

    invoke-static {p2, v0}, Lcom/horoqih/app/EventWebViewActivity;->access$200(Lcom/horoqih/app/EventWebViewActivity;Ljava/lang/String;)Ljava/lang/String;

    move-result-object p2

    invoke-virtual {p1, p2}, Ljava/lang/String;->equalsIgnoreCase(Ljava/lang/String;)Z

    move-result p1

    xor-int/lit8 p1, p1, 0x1

    return p1
.end method
