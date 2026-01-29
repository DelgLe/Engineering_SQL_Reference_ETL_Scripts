"""
Pipeline Factory Module

Factory pattern for managing and executing pipeline steps with centralized registration,
metadata management, and flexible execution control.
"""

import logging
import time
from typing import Dict,  Callable, Any
from db_manager.db_operations import refresh_materialized_view, run_named_query
from config.queries import QUERIES
from config.materialized_views import MATERIALIZED_VIEWS
from typing import Optional, List

class PipelineFactory:

    """
    Factory for creating and managing pipelines and their step functions.
    Args:
        pipeline_name: Short name for the pipeline (e.g., 'file', 'laser')
        description: Description of the pipeline
        has_full_pipeline: Whether this pipeline supports running all steps at once
    """
    # Class-level registry for all pipeline instances
    registry = {}

    def __init__(self, pipeline_name: str, description: Optional[str] = None, has_full_pipeline: bool = True):
        self.pipeline_name = pipeline_name.lower()
        self.description = description or pipeline_name or ""
        self.has_full_pipeline = has_full_pipeline
        self._steps = {}
        self._step_order = []
        # Automatically register this instance in the class-level registry (lowercase)
        PipelineFactory.registry[self.pipeline_name] = self
    

    def register_query_step(self, step_name: str, query_name: str, description: str = "", 
                        include_in_full_pipeline: bool = True, params_function: Optional[Callable] = None):
        """
        Register a step that executes a named query from the QUERIES config.
        Args:
            step_name: Unique name for the step
            query_name: Name of the query in QUERIES config
            description: Human-readable description of the step
            include_in_full_pipeline: Whether to include in full pipeline execution
            params_function: Optional function to generate parameters for the query
        """
        
        def query_executor():
            params = params_function() if params_function else None
            result = run_named_query(query_name, params)
            logging.info(f"Query step '{step_name}' completed: {query_name}")
            return result
        

        self.register_step(step_name, query_executor, description, include_in_full_pipeline)

    def register_view_refresh_step(self, step_name: str, view_name: str, description: str = "", 
                        include_in_full_pipeline: bool = True):
        """
        Register a step that refreshes a materialized view.
        Args:
            step_name: Unique name for the step
            view_name: Name of the materialized view
            description: Human-readable description of the step
            include_in_full_pipeline: Whether to include in full pipeline execution
        """
        
        def view_executor():
            result = refresh_materialized_view(view_name)
            logging.info(f"Materialized view step '{step_name}' completed: {view_name}")
            return result

        self.register_step(step_name, view_executor, description, include_in_full_pipeline)

    def register_query_from_config(self, query_descriptions: Optional[Dict[str, str]] = None):
        """
        Automatically register steps for all queries in the QUERIES config.
        Args:
            query_descriptions: Optional mapping of query names to descriptions
        """
        
        descriptions = query_descriptions or {}
        
        for query_name in QUERIES.keys():
            step_name = f"{query_name}"
            description = descriptions.get(query_name, f"Execute {query_name} query")
            self.register_query_step(step_name, query_name, description, include_in_full_pipeline=False)

    def register_views_from_config(self, view_descriptions: Optional[Dict[str, str]] = None):
        """
        Automatically register steps for all materialized views in the MATERIALIZED_VIEWS config.
        Args:
            view_descriptions: Optional mapping of view names to descriptions
        """
        
        descriptions = view_descriptions or {}

        for view_name in MATERIALIZED_VIEWS.keys():
            step_name = f"{view_name}"
            description = descriptions.get(view_name, f"Refresh materialized view {view_name}")
            self.register_view_refresh_step(step_name, view_name, description, include_in_full_pipeline=True)

    def register_step(self, step_name: str, function: Callable, description: str = "", 
                    include_in_full_pipeline: bool = True, arg_names: Optional[List[str]] = None):
        """
        Register a pipeline step with the factory.
        Args:
            step_name: Unique name for the step
            function: Function to execute for this step
            description: Human-readable description of the step
            include_in_full_pipeline: Whether to include in full pipeline execution
            arg_names: List of argument names to extract from CLI and pass to the function
        """
        step_name_lc = step_name.lower()
        self._steps[step_name_lc] = {
            'function': function,
            'description': description,
            'include_in_full_pipeline': include_in_full_pipeline,
            'arg_names': arg_names or []
        }
        if include_in_full_pipeline and step_name_lc not in self._step_order:
            self._step_order.append(step_name_lc)

    def register_sub_pipeline(self, sub_pipeline : 'PipelineFactory'):
        """
        Register another PipelineFactory as a step in this pipeline.
        Args:
            sub_pipeline: PipelineFactory instance to register as a step
        """
        self.register_step(
            sub_pipeline.pipeline_name,
            lambda: sub_pipeline.run_pipeline(),
            description=sub_pipeline.description
        )    

    def get_step(self, name: str) -> Dict[str, Any]:
        """Get a step by name (case-insensitive)."""
        name_lc = name.lower()
        if name_lc not in self._steps:
            raise ValueError(f"Unknown step: {name}")
        return self._steps[name_lc]
    
    def get_all_steps(self) -> Dict[str, Dict[str, Any]]:
        """Get all registered steps."""
        return self._steps
    
    def get_pipeline_steps(self) -> List[Dict[str, Any]]:
        """Get steps that should be included in the full pipeline, in order."""
        return [self._steps[name] for name in self._step_order]
    
    def get_step_names(self) -> List[str]:
        """Get all step names for CLI choices (original case not preserved, all lowercase)."""
        return list(self._steps.keys())
    
    def get_pipeline_step_names(self) -> List[str]:
        """Get step names that are included in the full pipeline."""
        return self._step_order.copy()
    

    

    def run_step(self, step_name: str, cli_args: Optional[dict] = None, *args, **kwargs) -> Any:
        """
        Run a single pipeline step with error handling and support for argument metadata.
        Args:
            step_name: Name of the step to run
            cli_args: Dictionary of CLI arguments (from argparse)
            *args, **kwargs: Additional arguments to pass to the step function
        Returns:
            Result of the step function execution
        """
        step_name_lc = step_name.lower()
        if step_name_lc not in self._steps:
            raise ValueError(f"Unknown step: {step_name}")
        step_info = self._steps[step_name_lc]
        pipeline_name = self.pipeline_name
        logging.info(f"== Starting <{pipeline_name}> <{step_name}> ==")
        try:
            arg_names = step_info.get('arg_names', [])
            step_kwargs = {k: v for k, v in (cli_args or {}).items() if k in arg_names}
            result = step_info['function'](*args, **step_kwargs, **kwargs)
            logging.info(f"== Completed <{pipeline_name}> <{step_name}> ==")
            return result
        except Exception as e:
            logging.error(f"== <{pipeline_name}> <{step_name}> failed: {e} ==")
            raise
    
    def run_pipeline(self) -> int:
        """
        Run the complete pipeline in registered order, if allowed.
        Returns:
            0 if successful, 1 if failed
        """
        if not self.has_full_pipeline:
            logging.error(f"Pipeline '{self.pipeline_name}' does not support running all steps at once. Please specify a step.")
            return 1
        
        # Start timing full pipeline
        pipeline_start_time = time.time()
        step_count = len(self._step_order)
        logging.info(f"=== Starting <{self.pipeline_name}> Pipeline ({step_count} steps) ===")
        
        try:
            for step_name in self._step_order:
                self.run_step(step_name)
            
            # Calculate and log total pipeline time
            pipeline_end_time = time.time()
            total_duration = pipeline_end_time - pipeline_start_time
            logging.info(f"=== Complete <{self.pipeline_name}> Pipeline finished successfully in {total_duration:.2f} seconds ===")
            return 0
        except Exception as e:
            # Calculate time even for failures
            pipeline_end_time = time.time()
            total_duration = pipeline_end_time - pipeline_start_time
            logging.error(f"Pipeline failed after {total_duration:.2f} seconds: {e}")
            return 1

    def build_epilog(self, all_factories=None):
        """
        Dynamically build the epilog for argparse from registered pipeline steps.
        If all_factories is provided, list all pipelines and their short names.
        Shows additional arguments when functions support them.
        """
        epilog = "\nExamples:\n"
        
        # Show full pipeline example
        if self.pipeline_name == 'file':
            epilog += f"  python src/main.py                                    # Run complete {self.pipeline_name} pipeline (default)\n"
        else:
            epilog += f"  python src/main.py --pipeline {self.pipeline_name:<16}      # Run complete {self.pipeline_name} pipeline\n"
        
        # Show individual step examples
        for name, step in self.get_all_steps().items():
            desc = step.get('description', '')
            arg_names = step.get('arg_names', [])
            
            # Build argument examples
            arg_examples = ""
            if arg_names:
                arg_examples = " " + " ".join(f"--{arg}" for arg in arg_names)
                if len(arg_examples) > 30:  # Truncate if too long
                    arg_examples = f" --{arg_names[0]} ..."
            
            comment = f"# {desc}" if desc else ""
            
            if self.pipeline_name == 'file':
                # For file pipeline (default), don't need --pipeline argument
                base_cmd = f"  python src/main.py --step {name:<18}"
                epilog += f"{base_cmd}{arg_examples:<15} {comment}\n"
            else:
                # For other pipelines, include --pipeline argument
                base_cmd = f"  python src/main.py --pipeline {self.pipeline_name} --step {name:<12}"
                epilog += f"{base_cmd}{arg_examples:<15} {comment}\n"
        
        return epilog


def register_pipeline_step(factory: PipelineFactory, name: str, description: str = "", include_in_full_pipeline: bool = True):
    """
    Decorator to register a pipeline step with a factory.
    
    Args:
        factory: The factory instance to register with
        name: Step name
        description: Step description
        include_in_full_pipeline: Whether to include in full pipeline
    """
    def decorator(func):
        factory.register_step(name, func, description, include_in_full_pipeline)
        return func
    return decorator

