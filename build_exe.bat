@echo off
chcp 65001 >nul
cd /d %~dp0

echo ============================================
echo   打包 音频下载器.exe  -^>  release\音频下载器\
echo ============================================
pyinstaller.exe desktop.spec --noconfirm --clean --distpath dist_build --workpath build_tmp
if errorlevel 1 goto fail

echo.
echo [1/3] 拷贝 exe 与内部依赖...
if not exist "release\音频下载器" mkdir "release\音频下载器"
copy /Y "dist_build\音频下载器\音频下载器.exe" "release\音频下载器\" >nul
if exist "release\音频下载器\_internal" rmdir /S /Q "release\音频下载器\_internal"
xcopy /E /I /Y /Q "dist_build\音频下载器\_internal" "release\音频下载器\_internal" >nul

echo [2/4] 拷贝 YouTube 风控组件 tools ...
if not exist "release\音频下载器\tools" mkdir "release\音频下载器\tools"
rem JS 运行时：node 21MB（UPX 压过）替代 deno 93MB，bgutil 和 yt-dlp 都能用
xcopy /E /I /Y /Q "tools\node.exe" "release\音频下载器\tools\" >nul
xcopy /E /I /Y /Q "tools\qjs.exe" "release\音频下载器\tools\" >nul
if exist "release\音频下载器\tools\deno.exe" del /Q "release\音频下载器\tools\deno.exe" >nul 2>nul
if exist "release\音频下载器\tools\bgutil-ytdlp-pot-provider" rmdir /S /Q "release\音频下载器\tools\bgutil-ytdlp-pot-provider"
xcopy /E /I /Y /Q "tools\bgutil-ytdlp-pot-provider" "release\音频下载器\tools\bgutil-ytdlp-pot-provider" >nul

echo [3/4] 可写目录与 cookies ...
if not exist "release\音频下载器\downloads" mkdir "release\音频下载器\downloads"
rem 注意：不复制 cookies.txt —— 那是用户凭证，绝不能进发行包

echo [4/4] UPX 瘦身 ...
python.exe upx_pack.py

rmdir /S /Q dist_build 2>nul
rmdir /S /Q build_tmp 2>nul

echo.
echo ============================================
echo   完成！产物: release\音频下载器\音频下载器.exe
echo ============================================
pause
goto :eof

:fail
echo.
echo 打包失败，请看上面的错误信息
pause
