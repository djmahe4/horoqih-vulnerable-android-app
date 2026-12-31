.class public final Lcom/horoqih/app/MainActivity;
.super Landroidx/appcompat/app/AppCompatActivity;
.source "MainActivity.kt"


# annotations
.annotation runtime Lkotlin/Metadata;
    d1 = {
        "\u0000\u0018\n\u0002\u0018\u0002\n\u0002\u0018\u0002\n\u0002\u0008\u0002\n\u0002\u0010\u0002\n\u0000\n\u0002\u0018\u0002\n\u0000\u0018\u00002\u00020\u0001B\u0005\u00a2\u0006\u0002\u0010\u0002J\u0012\u0010\u0003\u001a\u00020\u00042\u0008\u0010\u0005\u001a\u0004\u0018\u00010\u0006H\u0014\u00a8\u0006\u0007"
    }
    d2 = {
        "Lcom/horoqih/app/MainActivity;",
        "Landroidx/appcompat/app/AppCompatActivity;",
        "()V",
        "onCreate",
        "",
        "savedInstanceState",
        "Landroid/os/Bundle;",
        "app_release"
    }
    k = 0x1
    mv = {
        0x1,
        0x9,
        0x0
    }
    xi = 0x30
.end annotation


# direct methods
.method public static synthetic $r8$lambda$m9Zn8a194xnnvROqwPWuVCVY8YI(Lcom/horoqih/app/MainActivity;Landroid/view/View;)V
    .locals 0

    invoke-static {p0, p1}, Lcom/horoqih/app/MainActivity;->onCreate$lambda$0(Lcom/horoqih/app/MainActivity;Landroid/view/View;)V

    return-void
.end method

.method public constructor <init>()V
    .locals 0

    .line 9
    invoke-direct {p0}, Landroidx/appcompat/app/AppCompatActivity;-><init>()V

    return-void
.end method

.method private static final onCreate$lambda$0(Lcom/horoqih/app/MainActivity;Landroid/view/View;)V
    .locals 2

    const-string p1, "this$0"

    invoke-static {p0, p1}, Lkotlin/jvm/internal/Intrinsics;->checkNotNullParameter(Ljava/lang/Object;Ljava/lang/String;)V

    .line 29
    new-instance p1, Landroid/content/Intent;

    move-object v0, p0

    check-cast v0, Landroid/content/Context;

    const-class v1, Lcom/horoqih/app/LoginActivity;

    invoke-direct {p1, v0, v1}, Landroid/content/Intent;-><init>(Landroid/content/Context;Ljava/lang/Class;)V

    .line 28
    invoke-virtual {p0, p1}, Lcom/horoqih/app/MainActivity;->startActivity(Landroid/content/Intent;)V

    .line 32
    invoke-virtual {p0}, Lcom/horoqih/app/MainActivity;->finish()V

    return-void
.end method


# virtual methods
.method protected onCreate(Landroid/os/Bundle;)V
    .locals 3

    .line 12
    invoke-super {p0, p1}, Landroidx/appcompat/app/AppCompatActivity;->onCreate(Landroid/os/Bundle;)V

    invoke-virtual {p0}, Lcom/horoqih/app/MainActivity;->getIntent()Landroid/content/Intent;

    move-result-object p1

    const-string v0, "EXTRA_STAY_OFFLINE"

    const/4 v1, 0x0

    invoke-virtual {p1, v0, v1}, Landroid/content/Intent;->getBooleanExtra(Ljava/lang/String;Z)Z

    move-result p1

    if-nez p1, :cond_stay_offline

    const-string p1, "event_mode_prefs"

    invoke-virtual {p0, p1, v1}, Lcom/horoqih/app/MainActivity;->getSharedPreferences(Ljava/lang/String;I)Landroid/content/SharedPreferences;

    move-result-object p1

    const-string v0, "mode"

    const-string v1, "offline"

    invoke-interface {p1, v0, v1}, Landroid/content/SharedPreferences;->getString(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;

    move-result-object p1

    const-string v0, "online"

    invoke-virtual {v0, p1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z

    move-result p1

    if-eqz p1, :cond_stay_offline

    new-instance p1, Landroid/content/Intent;

    const-class v0, Lcom/horoqih/app/EventWebViewActivity;

    invoke-direct {p1, p0, v0}, Landroid/content/Intent;-><init>(Landroid/content/Context;Ljava/lang/Class;)V

    invoke-virtual {p0, p1}, Lcom/horoqih/app/MainActivity;->startActivity(Landroid/content/Intent;)V

    invoke-virtual {p0}, Lcom/horoqih/app/MainActivity;->finish()V

    return-void

    :cond_stay_offline
    .line 13
    sget p1, Lcom/horoqih/app/R$layout;->activity_main:I

    invoke-virtual {p0, p1}, Lcom/horoqih/app/MainActivity;->setContentView(I)V

    .line 15
    new-instance p1, Lcom/horoqih/app/SessionManager;

    move-object v0, p0

    check-cast v0, Landroid/content/Context;

    invoke-direct {p1, v0}, Lcom/horoqih/app/SessionManager;-><init>(Landroid/content/Context;)V

    .line 17
    invoke-virtual {p1}, Lcom/horoqih/app/SessionManager;->isLoggedIn()Z

    move-result v1

    if-eqz v1, :cond_0

    .line 19
    new-instance v1, Landroid/content/Intent;

    const-class v2, Lcom/horoqih/app/DashboardActivity;

    invoke-direct {v1, v0, v2}, Landroid/content/Intent;-><init>(Landroid/content/Context;Ljava/lang/Class;)V

    const-string v0, "userId"

    .line 20
    invoke-virtual {p1}, Lcom/horoqih/app/SessionManager;->getUserId()I

    move-result p1

    invoke-virtual {v1, v0, p1}, Landroid/content/Intent;->putExtra(Ljava/lang/String;I)Landroid/content/Intent;

    .line 21
    invoke-virtual {p0, v1}, Lcom/horoqih/app/MainActivity;->startActivity(Landroid/content/Intent;)V

    .line 22
    invoke-virtual {p0}, Lcom/horoqih/app/MainActivity;->finish()V

    return-void

    .line 26
    :cond_0
    sget p1, Lcom/horoqih/app/R$id;->loginBtn:I

    invoke-virtual {p0, p1}, Lcom/horoqih/app/MainActivity;->findViewById(I)Landroid/view/View;

    move-result-object p1

    check-cast p1, Landroid/widget/Button;

    new-instance v0, Lcom/horoqih/app/MainActivity$$ExternalSyntheticLambda0;

    invoke-direct {v0, p0}, Lcom/horoqih/app/MainActivity$$ExternalSyntheticLambda0;-><init>(Lcom/horoqih/app/MainActivity;)V

    invoke-virtual {p1, v0}, Landroid/widget/Button;->setOnClickListener(Landroid/view/View$OnClickListener;)V

    invoke-virtual {p0}, Lcom/horoqih/app/MainActivity;->getResources()Landroid/content/res/Resources;

    move-result-object p1

    const-string v0, "onlineModeBtn"

    const-string v1, "id"

    invoke-virtual {p0}, Lcom/horoqih/app/MainActivity;->getPackageName()Ljava/lang/String;

    move-result-object v2

    invoke-virtual {p1, v0, v1, v2}, Landroid/content/res/Resources;->getIdentifier(Ljava/lang/String;Ljava/lang/String;Ljava/lang/String;)I

    move-result p1

    invoke-virtual {p0, p1}, Lcom/horoqih/app/MainActivity;->findViewById(I)Landroid/view/View;

    move-result-object p1

    if-eqz p1, :cond_no_online_btn

    new-instance v0, Lcom/horoqih/app/MainActivity$OnlineClickListener;

    invoke-direct {v0, p0}, Lcom/horoqih/app/MainActivity$OnlineClickListener;-><init>(Lcom/horoqih/app/MainActivity;)V

    invoke-virtual {p1, v0}, Landroid/view/View;->setOnClickListener(Landroid/view/View$OnClickListener;)V

    :cond_no_online_btn
    return-void
.end method
