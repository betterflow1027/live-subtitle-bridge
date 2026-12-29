package com.dogyeom.livesubtitle.service

import android.os.Handler
import android.os.Looper
import com.dogyeom.livesubtitle.core.HealthInfo
import com.dogyeom.livesubtitle.core.HealthParser
import com.dogyeom.livesubtitle.core.Protocol
import okhttp3.Call
import okhttp3.Callback
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import java.io.IOException
import java.util.concurrent.TimeUnit

/** `GET /health` 로 서버·프로바이더 가용성을 확인한다. */
object HealthClient {
    private val client = OkHttpClient.Builder()
        .connectTimeout(3, TimeUnit.SECONDS)
        .readTimeout(4, TimeUnit.SECONDS)
        .build()
    private val mainHandler = Handler(Looper.getMainLooper())

    fun check(serverUrl: String, token: String, onResult: (Result<HealthInfo>) -> Unit) {
        val healthUrl = Protocol.healthUrlFrom(serverUrl)
        if (healthUrl == null) {
            onResult(Result.failure(IllegalArgumentException("서버 주소 형식이 올바르지 않습니다")))
            return
        }
        val request = Request.Builder()
            .url(healthUrl)
            .header("Authorization", "Bearer ${token.trim()}")
            .build()
        client.newCall(request).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                mainHandler.post {
                    onResult(Result.failure(IOException("서버에 연결할 수 없습니다: ${e.message ?: e.javaClass.simpleName}")))
                }
            }

            override fun onResponse(call: Call, response: Response) {
                var code = 0
                var successful = false
                var body = ""
                response.use { r ->
                    code = r.code
                    successful = r.isSuccessful
                    body = r.body?.string() ?: ""
                }
                mainHandler.post {
                    when {
                        code == 401 -> onResult(Result.failure(SecurityException("토큰이 올바르지 않습니다 (401)")))
                        !successful -> onResult(Result.failure(IOException("서버 오류 (HTTP $code)")))
                        else -> {
                            val info = HealthParser.parse(body)
                            if (info == null) {
                                onResult(Result.failure(IOException("서버 응답을 해석할 수 없습니다")))
                            } else {
                                onResult(Result.success(info))
                            }
                        }
                    }
                }
            }
        })
    }
}
