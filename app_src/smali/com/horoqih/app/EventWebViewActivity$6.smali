.class Lcom/horoqih/app/EventWebViewActivity$6;
.super Ljava/lang/Object;
.source "EventWebViewActivity.java"

# interfaces
.implements Landroid/content/DialogInterface$OnClickListener;


# instance fields
.field final synthetic this$0:Lcom/horoqih/app/EventWebViewActivity;

.field final synthetic val$input:Landroid/widget/EditText;


# direct methods
.method constructor <init>(Lcom/horoqih/app/EventWebViewActivity;Landroid/widget/EditText;)V
    .locals 0

    iput-object p1, p0, Lcom/horoqih/app/EventWebViewActivity$6;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    iput-object p2, p0, Lcom/horoqih/app/EventWebViewActivity$6;->val$input:Landroid/widget/EditText;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public onClick(Landroid/content/DialogInterface;I)V
    .locals 2

    iget-object p1, p0, Lcom/horoqih/app/EventWebViewActivity$6;->val$input:Landroid/widget/EditText;

    invoke-virtual {p1}, Landroid/widget/EditText;->getText()Landroid/text/Editable;

    move-result-object p1

    invoke-virtual {p1}, Ljava/lang/Object;->toString()Ljava/lang/String;

    move-result-object p1

    invoke-virtual {p1}, Ljava/lang/String;->trim()Ljava/lang/String;

    move-result-object p1

    const-string p2, "http://"

    invoke-virtual {p1, p2}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z

    move-result p2

    if-nez p2, :cond_1

    const-string p2, "https://"

    invoke-virtual {p1, p2}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z

    move-result p2

    if-eqz p2, :cond_0

    goto :goto_0

    :cond_0
    iget-object p1, p0, Lcom/horoqih/app/EventWebViewActivity$6;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    const-string p2, "URL must start with http:// or https://"

    const/4 v0, 0x0

    invoke-static {p1, p2, v0}, Landroid/widget/Toast;->makeText(Landroid/content/Context;Ljava/lang/CharSequence;I)Landroid/widget/Toast;

    move-result-object p1

    invoke-virtual {p1}, Landroid/widget/Toast;->show()V

    return-void

    :cond_1
    :goto_0
    iget-object p2, p0, Lcom/horoqih/app/EventWebViewActivity$6;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    const-string v0, "event_mode_prefs"

    const/4 v1, 0x0

    invoke-virtual {p2, v0, v1}, Lcom/horoqih/app/EventWebViewActivity;->getSharedPreferences(Ljava/lang/String;I)Landroid/content/SharedPreferences;

    move-result-object p2

    invoke-interface {p2}, Landroid/content/SharedPreferences;->edit()Landroid/content/SharedPreferences$Editor;

    move-result-object p2

    const-string v0, "server_url"

    invoke-interface {p2, v0, p1}, Landroid/content/SharedPreferences$Editor;->putString(Ljava/lang/String;Ljava/lang/String;)Landroid/content/SharedPreferences$Editor;

    move-result-object p1

    invoke-interface {p1}, Landroid/content/SharedPreferences$Editor;->apply()V

    iget-object p1, p0, Lcom/horoqih/app/EventWebViewActivity$6;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    invoke-virtual {p1}, Lcom/horoqih/app/EventWebViewActivity;->loadEventServer()V

    return-void
.end method
