# 이중 자막 (com.dogyeom.livesubtitle) ProGuard 규칙
# kotlinx.serialization 은 @Serializable 없이 JsonObject 빌더만 쓰므로 별도 keep 이 필요 없다.
-keep class com.dogyeom.livesubtitle.core.** { *; }
-dontwarn org.jetbrains.annotations.**
-dontwarn okhttp3.internal.platform.**
-dontwarn org.conscrypt.**
-dontwarn org.bouncycastle.**
-dontwarn org.openjsse.**
