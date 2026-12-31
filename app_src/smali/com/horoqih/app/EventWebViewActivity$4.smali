.class Lcom/horoqih/app/EventWebViewActivity$4;
.super Ljava/lang/Object;
.source "EventWebViewActivity.java"

# interfaces
.implements Landroid/view/View$OnClickListener;


# instance fields
.field final synthetic this$0:Lcom/horoqih/app/EventWebViewActivity;


# direct methods
.method constructor <init>(Lcom/horoqih/app/EventWebViewActivity;)V
    .locals 0

    iput-object p1, p0, Lcom/horoqih/app/EventWebViewActivity$4;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    invoke-direct {p0}, Ljava/lang/Object;-><init>()V

    return-void
.end method


# virtual methods
.method public onClick(Landroid/view/View;)V
    .locals 0

    iget-object p1, p0, Lcom/horoqih/app/EventWebViewActivity$4;->this$0:Lcom/horoqih/app/EventWebViewActivity;

    invoke-virtual {p1}, Lcom/horoqih/app/EventWebViewActivity;->loadEventServer()V

    return-void
.end method
