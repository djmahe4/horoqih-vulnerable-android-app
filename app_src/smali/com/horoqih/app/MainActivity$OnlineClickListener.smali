.class Lcom/horoqih/app/MainActivity$OnlineClickListener;
.super Ljava/lang/Object;
.source "MainActivity.kt"

# interfaces
.implements Landroid/view/View$OnClickListener;


# instance fields
.field final synthetic this$0:Lcom/horoqih/app/MainActivity;


# direct methods
.method constructor <init>(Lcom/horoqih/app/MainActivity;)V
    .locals 0

    iput-object p1, p0, Lcom/horoqih/app/MainActivity$OnlineClickListener;->this$0:Lcom/horoqih/app/MainActivity;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public onClick(Landroid/view/View;)V
    .locals 3

    iget-object p1, p0, Lcom/horoqih/app/MainActivity$OnlineClickListener;->this$0:Lcom/horoqih/app/MainActivity;

    const-string v0, "event_mode_prefs"

    const/4 v1, 0x0

    invoke-virtual {p1, v0, v1}, Lcom/horoqih/app/MainActivity;->getSharedPreferences(Ljava/lang/String;I)Landroid/content/SharedPreferences;

    move-result-object v0

    invoke-interface {v0}, Landroid/content/SharedPreferences;->edit()Landroid/content/SharedPreferences$Editor;

    move-result-object v0

    const-string v1, "mode"

    const-string v2, "online"

    invoke-interface {v0, v1, v2}, Landroid/content/SharedPreferences$Editor;->putString(Ljava/lang/String;Ljava/lang/String;)Landroid/content/SharedPreferences$Editor;

    move-result-object v0

    invoke-interface {v0}, Landroid/content/SharedPreferences$Editor;->apply()V

    new-instance v0, Landroid/content/Intent;

    const-class v1, Lcom/horoqih/app/EventWebViewActivity;

    invoke-direct {v0, p1, v1}, Landroid/content/Intent;-><init>(Landroid/content/Context;Ljava/lang/Class;)V

    invoke-virtual {p1, v0}, Lcom/horoqih/app/MainActivity;->startActivity(Landroid/content/Intent;)V

    invoke-virtual {p1}, Lcom/horoqih/app/MainActivity;->finish()V

    return-void
.end method
