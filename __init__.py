"""
ComfyUI User Profiles - Profile-based input/output folder management
Shows a profile selector on startup with password authentication.
"""

__version__ = "1.0.0"

import traceback

# Web directory for frontend assets
WEB_DIRECTORY = "web"

# No nodes needed for this extension - it's purely a server extension
NODE_CLASS_MAPPINGS = {}
NODE_DISPLAY_NAME_MAPPINGS = {}


def setup_routes():
    """Register API routes for profile management."""
    try:
        import server
        from aiohttp import web
        from .profile_manager import ProfileManager

        # Initialize profile manager
        profile_manager = ProfileManager()

        @server.PromptServer.instance.routes.get("/user-profiles/list")
        async def list_profiles(request):
            """List all available profiles (without passwords)."""
            profiles = profile_manager.list_profiles()
            return web.json_response({
                "profiles": profiles,
                "current_profile": profile_manager.current_profile
            })

        @server.PromptServer.instance.routes.post("/user-profiles/authenticate")
        async def authenticate(request):
            """Authenticate and activate a profile."""
            data = await request.json()
            profile_name = data.get("profile_name")
            password = data.get("password", "")

            success, message = profile_manager.authenticate(profile_name, password)

            if success:
                return web.json_response({
                    "success": True,
                    "message": message,
                    "profile": profile_manager.get_profile_info(profile_name)
                })
            else:
                return web.json_response({
                    "success": False,
                    "message": message
                }, status=401)

        @server.PromptServer.instance.routes.post("/user-profiles/create")
        async def create_profile(request):
            """Create a new profile."""
            data = await request.json()
            profile_name = data.get("profile_name")
            password = data.get("password", "")
            input_folder = data.get("input_folder", "")
            output_folder = data.get("output_folder", "")
            encrypt_folders = data.get("encrypt_folders", False)

            success, message = profile_manager.create_profile(
                profile_name, password, input_folder, output_folder, encrypt_folders
            )

            if success:
                return web.json_response({
                    "success": True,
                    "message": message
                })
            else:
                return web.json_response({
                    "success": False,
                    "message": message
                }, status=400)

        @server.PromptServer.instance.routes.post("/user-profiles/update")
        async def update_profile(request):
            """Update an existing profile."""
            data = await request.json()
            profile_name = data.get("profile_name")
            current_password = data.get("current_password", "")
            new_password = data.get("new_password")
            input_folder = data.get("input_folder")
            output_folder = data.get("output_folder")
            encrypt_folders = data.get("encrypt_folders")

            success, message = profile_manager.update_profile(
                profile_name, current_password, new_password, input_folder, output_folder, encrypt_folders
            )

            if success:
                return web.json_response({
                    "success": True,
                    "message": message
                })
            else:
                return web.json_response({
                    "success": False,
                    "message": message
                }, status=400)

        @server.PromptServer.instance.routes.post("/user-profiles/delete")
        async def delete_profile(request):
            """Delete a profile."""
            data = await request.json()
            profile_name = data.get("profile_name")
            password = data.get("password", "")

            success, message = profile_manager.delete_profile(profile_name, password)

            if success:
                return web.json_response({
                    "success": True,
                    "message": message
                })
            else:
                return web.json_response({
                    "success": False,
                    "message": message
                }, status=400)

        @server.PromptServer.instance.routes.get("/user-profiles/status")
        async def get_status(request):
            """Get current authentication status."""
            return web.json_response({
                "authenticated": profile_manager.is_authenticated,
                "current_profile": profile_manager.current_profile,
                "input_folder": profile_manager.get_current_input_folder(),
                "output_folder": profile_manager.get_current_output_folder()
            })

        @server.PromptServer.instance.routes.post("/user-profiles/logout")
        async def logout(request):
            """Logout from current profile (encrypts folders if enabled)."""
            success, message = profile_manager.logout()
            return web.json_response({
                "success": success,
                "message": message
            })

        @server.PromptServer.instance.routes.get("/user-profiles/encryption-status")
        async def get_encryption_status(request):
            """Get encryption status for a profile."""
            profile_name = request.query.get("profile_name", "")
            if not profile_name:
                return web.json_response({
                    "error": "profile_name is required"
                }, status=400)

            status = profile_manager.get_encryption_status(profile_name)
            return web.json_response(status)

        @server.PromptServer.instance.routes.get("/user-profiles/file-counts/logout")
        async def get_logout_file_counts(request):
            """Get count of files that will be encrypted on logout."""
            counts = profile_manager.get_file_counts_for_logout()
            return web.json_response(counts)

        @server.PromptServer.instance.routes.get("/user-profiles/file-counts/login")
        async def get_login_file_counts(request):
            """Get count of files that will be decrypted on login."""
            profile_name = request.query.get("profile_name", "")
            if not profile_name:
                return web.json_response({
                    "error": "profile_name is required"
                }, status=400)
            counts = profile_manager.get_file_counts_for_login(profile_name)
            return web.json_response(counts)

        @server.PromptServer.instance.routes.post("/user-profiles/logout-progress")
        async def logout_with_progress(request):
            """Logout with SSE progress updates for encryption."""
            import json as json_module
            import asyncio

            response = web.StreamResponse(
                status=200,
                reason='OK',
                headers={
                    'Content-Type': 'text/event-stream',
                    'Cache-Control': 'no-cache',
                    'Connection': 'keep-alive',
                    'X-Accel-Buffering': 'no',
                }
            )
            await response.prepare(request)

            try:
                for update in profile_manager.logout_with_progress():
                    data = f"data: {json_module.dumps(update)}\n\n"
                    await response.write(data.encode('utf-8'))
                    await asyncio.sleep(0.01)  # Small delay to allow UI to update
            except Exception as e:
                error_data = f"data: {json_module.dumps({'type': 'error', 'message': str(e)})}\n\n"
                await response.write(error_data.encode('utf-8'))

            await response.write_eof()
            return response

        @server.PromptServer.instance.routes.post("/user-profiles/authenticate-progress")
        async def authenticate_with_progress(request):
            """Authenticate with SSE progress updates for decryption."""
            import json as json_module
            import asyncio

            data = await request.json()
            profile_name = data.get("profile_name")
            password = data.get("password", "")

            response = web.StreamResponse(
                status=200,
                reason='OK',
                headers={
                    'Content-Type': 'text/event-stream',
                    'Cache-Control': 'no-cache',
                    'Connection': 'keep-alive',
                    'X-Accel-Buffering': 'no',
                }
            )
            await response.prepare(request)

            try:
                for update in profile_manager.authenticate_with_progress(profile_name, password):
                    data_str = f"data: {json_module.dumps(update)}\n\n"
                    await response.write(data_str.encode('utf-8'))
                    await asyncio.sleep(0.01)
            except Exception as e:
                error_data = f"data: {json_module.dumps({'type': 'error', 'message': str(e)})}\n\n"
                await response.write(error_data.encode('utf-8'))

            await response.write_eof()
            return response

        print("\033[92m[User Profiles] Routes registered successfully!\033[0m")

    except Exception as e:
        print(f"\033[91m[User Profiles] Error setting up routes: {e}\033[0m")
        traceback.print_exc()

# Setup routes when module is loaded
setup_routes()

print("\033[92m[User Profiles] Extension loaded!\033[0m")
